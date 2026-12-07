"""Paper-style dependency patches for the supported C/Make profile."""

import difflib
import re
from collections import defaultdict
from pathlib import PurePosixPath


VARIABLE = re.compile(r'\$\((\w+)\)')
WILDCARD = re.compile(r'\$\(wildcard ([\w./-]+/\*\.h)\)')
PATTERN_RECIPE = '%.o: %.c\n\tgcc $(CFLAGS) -c $< -o $@'
DEPFILE_RECIPE = '%.o: %.c\n\tgcc $(CFLAGS) -MMD -MP -c $< -o $@'
OBJECTS = ('main.o', 'helper.o')
DEPFILES = '-include main.d helper.d'


def has_pattern_recipe(makefile):
    return any(re.search('^' + re.escape(recipe) + '$', makefile, re.M)
               for recipe in (PATTERN_RECIPE, DEPFILE_RECIPE))


def depfile_dependencies(project, makefile, target):
    if DEPFILE_RECIPE not in makefile or DEPFILES not in makefile.splitlines():
        return []
    path = project / target.replace('.o', '.d')
    if not path.is_file():
        return []
    rules = path.read_text().replace('\\\n', ' ').splitlines()
    if not rules or not rules[0].startswith(target + ':'):
        raise ValueError('UNSUPPORTED_DEPFILE')
    return rules[0].split(':', 1)[1].split()


def implicit_patch(makefile, edges, proposal):
    if (not isinstance(proposal, dict) or set(proposal) != {'strategy'}
            or proposal['strategy'] not in ('depfiles', 'target_prerequisites')):
        raise ValueError('INVALID_MODEL_PROPOSAL')
    if (not has_pattern_recipe(makefile) or DEPFILE_RECIPE in makefile
            or any(target not in OBJECTS for target in edges)):
        raise ValueError('UNSUPPORTED_IMPLICIT_RULE')
    changed = makefile
    if proposal['strategy'] == 'depfiles':
        clean_recipe = '\trm -f main.o helper.o app'
        if clean_recipe not in makefile.splitlines() or DEPFILES in makefile.splitlines():
            raise ValueError('UNSUPPORTED_IMPLICIT_RULE')
        changed = changed.replace(PATTERN_RECIPE, DEPFILE_RECIPE, 1)
        changed = changed.replace(clean_recipe + '\n', clean_recipe + ' main.d helper.d\n', 1)
        changed = changed.rstrip('\n') + '\n\n' + DEPFILES + '\n'
    else:
        for target, dependencies in edges.items():
            matches = list(re.finditer(r'^' + re.escape(target) + r':[^\n]*$', changed, re.M))
            if len(matches) > 1:
                raise ValueError('UNSUPPORTED_TARGET')
            additions = ' '.join(sorted(dependencies))
            if matches:
                rule = matches[0]
                changed = changed[:rule.end()] + ' ' + additions + changed[rule.end():]
            else:
                changed = changed.rstrip('\n') + f'\n{target}: {additions}\n'
    return ''.join(difflib.unified_diff(makefile.splitlines(True), changed.splitlines(True),
                                       fromfile='a/Makefile', tofile='b/Makefile'))


def wildcard_files(project, pattern):
    path = PurePosixPath(pattern)
    if path.is_absolute() or '..' in path.parts:
        raise ValueError('UNSUPPORTED_DECLARATION')
    # GNU Make ignores dotfiles unless the glob starts with a dot.
    return sorted(p.relative_to(project).as_posix() for p in project.glob(pattern)
                  if not p.name.startswith('.'))


def hybrid_additions(project, missing):
    groups = defaultdict(set)
    for dependency in sorted(missing):
        path = PurePosixPath(dependency)
        if path.suffix == '.h' and path.parent != PurePosixPath('.'):
            groups[path.parent].add(dependency)
    additions = set(missing)
    for directory, dependencies in groups.items():
        pattern = f'{directory}/*.h'
        if len(dependencies) > 1 and set(wildcard_files(project, pattern)) == dependencies:
            additions -= dependencies
            additions.add(f'$(wildcard {pattern})')
    return sorted(additions)


def explicit_patch(project, makefile, edges):
    """Apply Section III-D conversions to one simple explicit rule per target."""
    edits = []
    for target, dependencies in edges.items():
        matches = list(re.finditer(r'^' + re.escape(target) + r':[ \t]+([^\n]+)$', makefile, re.M))
        if len(matches) != 1:
            raise ValueError('UNSUPPORTED_TARGET')
        rule = matches[0]
        raw = rule[1]
        refs = VARIABLE.findall(raw)
        prefix = ''
        if refs and all(VARIABLE.fullmatch(token) for token in raw.split()):
            style = 'macro'
            stem = 'MDFIXER_' + re.sub(r'\W', '_', target).upper() + '_DEPS'
            name = stem
            suffix = 2
            while re.search(r'\b' + re.escape(name) + r'\b', makefile):
                name = f'{stem}_{suffix}'
                suffix += 1
            prefix = f'{name} = {" ".join(sorted(dependencies))}\n'
            additions = [f'$({name})']
        elif refs:
            style = 'mixed'
            additions = hybrid_additions(project, dependencies)
        else:
            style = 'direct'
            additions = sorted(dependencies)
        makefile = (makefile[:rule.start()] + prefix + rule[0] + ' '
                    + ' '.join(additions) + makefile[rule.end():])
        edits.extend({'target': target, 'dependency': dependency, 'style': style}
                     for dependency in sorted(dependencies))
    return makefile, edits

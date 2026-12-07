"""Paper-style dependency patches for the supported C/Make profile."""

import re
from collections import defaultdict
from pathlib import PurePosixPath


VARIABLE = re.compile(r'\$\((\w+)\)')
WILDCARD = re.compile(r'\$\(wildcard ([\w./-]+/\*\.h)\)')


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

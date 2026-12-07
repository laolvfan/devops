"""Generate isolated fixtures and produce before/after evidence for the MDFixer demo."""

import argparse
from pathlib import Path

from lab import commit, fixture, save, scan
from mdfixer import PATTERN_RECIPE
from repair_mdfixer import repair


def demo(out, live, model):
    out.mkdir(parents=True)
    shared = out / 'shared-project'
    fixture(shared, 'macro')
    makefile = shared / 'Makefile'
    makefile.write_text(makefile.read_text().replace('helper.o: helper.c', 'helper.o: helper.c $(DEPS)'))
    commit(shared, 'share dependency variable between targets')
    report = scan(shared)
    old = repair(shared, report, out / 'shared-teaching', strategy='teaching')
    new = repair(shared, report, out / 'shared-paper')

    implicit = out / 'implicit-project'
    fixture(implicit)
    makefile = implicit / 'Makefile'
    original = makefile.read_text()
    makefile.write_text(original[:original.index('main.o:')] + PATTERN_RECIPE + '\n'
                        + original[original.index('.PHONY:'):])
    commit(implicit, 'use implicit pattern rule')
    pattern = repair(implicit, scan(implicit), out / 'implicit',
                     model=model, proposal=None if live else {'strategy': 'depfiles'})
    summary = {
        'teaching_shared': old, 'paper_shared': new, 'paper_implicit': pattern,
        'implicit_source': 'deepseek' if live else 'replay',
    }
    save(out / 'summary.json', summary)
    return (not old['accepted'] and old['checks'].get('no_new_redundant') is False
            and new['accepted'] and pattern['accepted'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--live', action='store_true', help='Request repair of the generated fixture from DeepSeek')
    parser.add_argument('--deepseek-model', default='deepseek-flash')
    args = parser.parse_args()
    try:
        passed = demo(args.out.resolve(), args.live, args.deepseek_model)
    except (OSError, ValueError) as error:
        parser.exit(1, str(error) + '\n')
    print(args.out.resolve() / 'summary.json')
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())

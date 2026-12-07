import tempfile
import unittest
from pathlib import Path

from lab import commit, fixture, patch, run, scan


class ExplicitRepairTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = self.root / 'project'

    def apply(self, diff):
        candidate = self.root / 'candidate.patch'
        candidate.write_text(diff)
        run(['git', 'apply', str(candidate)], self.project)

    def test_target_conversion(self):
        fixture(self.project)
        diff, _ = patch(self.project, scan(self.project), strategy='paper')
        self.apply(diff)
        self.assertEqual(scan(self.project)['declared']['main.o'], ['config.h', 'main.c', 'unused.h'])

    def test_shared_macro_is_unchanged_and_helper_does_not_rebuild(self):
        fixture(self.project, 'macro')
        makefile = self.project / 'Makefile'
        makefile.write_text(makefile.read_text().replace('helper.o: helper.c', 'helper.o: helper.c $(DEPS)'))
        commit(self.project, 'share variable across two targets')
        report = scan(self.project)
        original = makefile.read_text()
        old_diff, _ = patch(self.project, report)
        self.apply(old_diff)
        self.assertIn(['REDUNDANT', 'helper.o', 'config.h'], scan(self.project, report)['added'])
        run(['make', 'app'], self.project)
        run(['touch', '-d', '2035-01-01', 'config.h'], self.project)
        self.assertIn('-c helper.c', run(['make', '-n', 'app'], self.project))
        run(['git', 'restore', 'Makefile', 'config.h'], self.project)
        diff, _ = patch(self.project, report, strategy='paper')
        self.assertEqual(makefile.read_text(), original)
        self.apply(diff)
        self.assertIn('DEPS = main.c unused.h\n', makefile.read_text())
        self.assertEqual(scan(self.project, report)['added'], [])
        run(['make', 'clean'], self.project)
        run(['make', 'app'], self.project)
        run(['touch', '-d', '2035-01-01', 'config.h'], self.project)
        commands = run(['make', '-n', 'app'], self.project)
        self.assertIn('-c main.c', commands)
        self.assertNotIn('-c helper.c', commands)

    def test_hybrid_wildcard_only_covers_required_headers(self):
        for extra_file in (False, True):
            with self.subTest(extra_file=extra_file):
                self.project = self.root / str(extra_file)
                fixture(self.project, 'mixed')
                headers = self.project / 'include'
                headers.mkdir()
                for name in ('one.h', 'two.h'):
                    (headers / name).write_text('/* header */\n')
                if extra_file:
                    (headers / 'unrelated.h').write_text('/* unused */\n')
                source = self.project / 'main.c'
                source.write_text('#include "include/one.h"\n#include "include/two.h"\n' + source.read_text())
                commit(self.project, 'add directory of included headers')
                report = scan(self.project)
                diff, _ = patch(self.project, report, strategy='paper')
                self.assertEqual('$(wildcard include/*.h)' in diff, not extra_file)
                self.apply(diff)
                after = scan(self.project, report)
                self.assertFalse(any(f['type'] == 'MISSING' for f in after['findings']))
                self.assertEqual(after['added'], [])

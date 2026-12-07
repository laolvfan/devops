import tempfile
import unittest
from pathlib import Path

from lab import commit, fixture, patch, run, scan


class RepairFixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = self.root / 'project'

    def apply(self, diff):
        candidate = self.root / 'candidate.patch'
        candidate.write_text(diff)
        run(['git', 'apply', str(candidate)], self.project)


class ExplicitRepairTests(RepairFixture):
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


class ImplicitRepairTests(RepairFixture):
    def make_pattern_fixture(self):
        fixture(self.project)
        makefile = self.project / 'Makefile'
        original = makefile.read_text()
        main = original.index('main.o:')
        clean = original.index('.PHONY:')
        makefile.write_text(original[:main] + '%.o: %.c\n\tgcc $(CFLAGS) -c $< -o $@\n' + original[clean:])
        commit(self.project, 'use pattern recipe for object files')
        return makefile

    def test_depfile_proposal_rebuilds_and_rechecks(self):
        from lab import validate
        from mdfixer import implicit_patch

        makefile = self.make_pattern_fixture()
        original = makefile.read_text()
        report = scan(self.project)
        self.assertIn(['MISSING', 'main.o', 'config.h'], report['added'])
        diff = implicit_patch(original, {'main.o': {'config.h'}}, {'strategy': 'depfiles'})
        candidate = self.root / 'candidate.patch'
        candidate.write_text(diff)
        result = validate(self.project, candidate, self.root / 'verification', baseline=report)
        self.assertTrue(result['accepted'], result)
        self.assertIn('-MMD -MP', makefile.read_text())
        log = (self.root / 'verification/incremental.log').read_text()
        self.assertIn('-c main.c', log)
        self.assertNotIn('-c helper.c', log)

    def test_invalid_proposal_is_rejected_before_apply(self):
        from mdfixer import implicit_patch

        makefile = self.make_pattern_fixture()
        original = makefile.read_text()
        with self.assertRaisesRegex(ValueError, 'INVALID_MODEL_PROPOSAL'):
            implicit_patch(original, {'main.o': {'config.h'}}, {'strategy': 'rewrite_recipe'})
        self.assertEqual(makefile.read_text(), original)

    def test_target_prerequisite_proposal_preserves_pattern_recipe(self):
        from lab import validate

        makefile = self.make_pattern_fixture()
        report = scan(self.project)
        diff, _ = patch(self.project, report, strategy='paper',
                        proposal={'strategy': 'target_prerequisites'})
        self.assertIn('+main.o: config.h', diff)
        self.assertNotIn('-%.o:', diff)
        candidate = self.root / 'candidate.patch'
        candidate.write_text(diff)
        self.assertTrue(validate(self.project, candidate, self.root / 'verification',
                                 baseline=report)['accepted'])
        self.assertIn('%.o: %.c', makefile.read_text())

    def test_api_candidate_flows_through_validation(self):
        import json
        from unittest.mock import patch as mock_patch
        from repair_mdfixer import repair

        makefile = self.make_pattern_fixture()
        original = makefile.read_bytes()
        report = scan(self.project)
        with mock_patch('repair_mdfixer.request_proposal', return_value={'strategy': 'depfiles'}) as api:
            result = repair(self.project, report, self.root / 'run', model='deepseek-flash')
        api.assert_called_once()
        self.assertTrue(result['accepted'])
        self.assertEqual(makefile.read_bytes(), original)
        self.assertTrue((self.root / 'run/candidate.patch').exists())
        self.assertEqual(json.loads((self.root / 'run/validation/added-redundant.json').read_text()), [])

    def test_api_uses_json_and_checks_response(self):
        import io
        import json
        from unittest.mock import patch as mock_patch
        from repair_mdfixer import request_proposal

        content = json.dumps({'strategy': 'target_prerequisites'})
        response = {'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]}
        with mock_patch.dict('os.environ', {'DEEPSEEK_API_KEY': 'local-test-value'}):
            with mock_patch('repair_mdfixer.urlopen', return_value=io.BytesIO(json.dumps(response).encode())) as send:
                self.assertEqual(request_proposal('deepseek-flash', 'test prompt'),
                                 {'strategy': 'target_prerequisites'})
        request = send.call_args.args[0]
        self.assertEqual(request.full_url, 'https://api.deepseek.com/chat/completions')
        self.assertEqual(json.loads(request.data)['response_format'], {'type': 'json_object'})
        self.assertEqual(json.loads(request.data)['thinking'], {'type': 'disabled'})

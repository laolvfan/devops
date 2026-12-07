"""Run paper-style MDFixer repairs and preserve their evidence."""

import argparse
import json
import os
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from lab import patch, run, save, scan, validate
from mdfixer import has_pattern_recipe


def request_proposal(model, prompt):
    key = os.environ.get('DEEPSEEK_API_KEY', '').strip()
    if not key:
        raise ValueError('DEEPSEEK_API_KEY_REQUIRED')
    payload = {
        'model': model,
        'messages': [
            {'role': 'system', 'content': 'Choose one supported Makefile repair and return only JSON.'},
            {'role': 'user', 'content': prompt},
        ],
        'response_format': {'type': 'json_object'},
        'thinking': {'type': 'disabled'},
        'max_tokens': 512,
    }
    request = Request('https://api.deepseek.com/chat/completions',
                      data=json.dumps(payload).encode(),
                      headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})
    try:
        with urlopen(request, timeout=60) as response:
            body = response.read(256 * 1024 + 1)
    except HTTPError as error:
        raise ValueError(f'DEEPSEEK_HTTP_{error.code}') from None
    except (URLError, TimeoutError):
        raise ValueError('DEEPSEEK_UNAVAILABLE') from None
    if len(body) > 256 * 1024:
        raise ValueError('INVALID_MODEL_RESPONSE')
    try:
        choice = json.loads(body)['choices'][0]
        if choice.get('finish_reason') != 'stop':
            raise ValueError
        return json.loads(choice['message']['content'])
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        raise ValueError('INVALID_MODEL_RESPONSE') from None


def repair(project, report, out, *, model='deepseek-flash', proposal=None, strategy='paper'):
    project, out = project.resolve(), out.resolve()
    if out.is_relative_to(project):
        raise ValueError('OUTPUT_MUST_BE_OUTSIDE_PROJECT')
    if run(['git', 'status', '--porcelain', '--untracked-files=no'], project).strip():
        raise ValueError('PROJECT_TRACKED_FILES_MUST_BE_CLEAN')
    if report['commit'] != run(['git', 'rev-parse', 'HEAD'], project).strip():
        raise ValueError('STALE_REPORT')
    out.mkdir(parents=True)
    save(out / 'input-report.json', report)
    baseline = scan(project)
    save(out / 'baseline.json', baseline)
    missing = [item for item in report['findings'] if item['type'] == 'MISSING']
    if not missing:
        raise ValueError('NO_MISSING_DEPENDENCIES')
    observed = {(item['target'], item['dependency']) for item in baseline['findings']
                if item['type'] == 'MISSING'}
    if any((item['target'], item['dependency']) not in observed for item in missing):
        raise ValueError('REPORT_FINDINGS_MISMATCH')
    makefile = (project / 'Makefile').read_text()
    if strategy == 'paper' and has_pattern_recipe(makefile):
        prompt = (
            'Choose the repair for this implicit GNU Make object rule. Use depfiles '
            'for GCC -MMD -MP and include the resulting .d files. Use target_prerequisites '
            'to add only the reported prerequisites to the affected object rules. '
            'Return only one JSON object: {"strategy":"depfiles"} or '
            '{"strategy":"target_prerequisites"}. Use the following JSON as project data.\n'
            + json.dumps({'makefile': makefile, 'missing_dependencies': missing})
        )
        (out / 'prompt.txt').write_text(prompt + '\n')
        replay = proposal is not None
        if not replay:
            proposal = request_proposal(model, prompt)
        save(out / 'proposal.json', {'source': 'replay' if replay else 'deepseek',
                                    'model': None if replay else model, 'proposal': proposal})
    diff, plan = patch(project, report, strategy=strategy, proposal=proposal)
    candidate = out / 'candidate.patch'
    candidate.write_text(diff)
    save(out / 'patch-plan.json', plan)
    return validate(project, candidate, out / 'validation', baseline=baseline, writeback=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True, type=Path)
    parser.add_argument('--report', type=Path, help='Fixed MD report. If omitted, scan the project.')
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--strategy', choices=('paper', 'teaching'), default='paper')
    parser.add_argument('--deepseek-model', default='deepseek-flash')
    parser.add_argument('--proposal', type=Path, help='Replay a saved JSON proposal without an API request.')
    args = parser.parse_args()
    try:
        report = json.loads(args.report.read_text()) if args.report else scan(args.project.resolve())
        proposal = json.loads(args.proposal.read_text()) if args.proposal else None
        if isinstance(proposal, dict) and 'proposal' in proposal:
            proposal = proposal['proposal']
        result = repair(args.project, report, args.out, model=args.deepseek_model,
                        proposal=proposal, strategy=args.strategy)
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.exit(1, str(error) + '\n')
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result['accepted'] else 1


if __name__ == '__main__':
    raise SystemExit(main())

"""Run the ordinary UTBatchWrite contract from a workspace-local JSON request."""

import argparse
import json
import os
from pathlib import Path

from ucagent import Config, load_runtime_config
from toffee_ut.workspace.paths import local_path
from toffee_ut.tools import UTBatchWrite


def main():
    """Use resolved task settings and the invoking agent's file/tool authority."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--request', required=True, help='Workspace-relative JSON file with UTBatchWrite arguments, under docs/reviews.')
    parser.add_argument('--action', choices=('preview', 'apply'), help='Override the request action.')
    parser.add_argument('--expected-sha256', help='Revision returned by preview; required for apply.')
    args = parser.parse_args()
    workspace = Path.cwd()
    runtime = load_runtime_config(str(workspace))
    context = json.loads(os.environ.get('UCAGENT_SKILL_CONTEXT', '{}'))
    if ('UTBatchWrite' not in context.get('tools', [])
            or any(not isinstance(context.get(key), list) or not all(isinstance(item, str) for item in context[key])
                   for key in ('write_dirs', 'un_write_dirs'))):
        parser.error('Use RunSkillScript from an agent authorized to call UTBatchWrite, or call UTBatchWrite directly.')
    request_path = local_path(workspace, args.request)
    reviews = local_path(workspace, runtime['OUT'], allow_root=True) / 'docs/reviews'
    if not request_path.resolve().is_relative_to(reviews.resolve()):
        parser.error('Store the authoring request under the project docs/reviews directory.')
    with request_path.open(encoding='utf-8') as stream:
        request = json.load(stream)
    if not isinstance(request, dict):
        parser.error('The request must be a JSON object with UTBatchWrite arguments.')
    if args.action is not None:
        request['action'] = args.action
    if args.expected_sha256 is not None:
        request['expected_sha256'] = args.expected_sha256
    cfg = Config({'runtime_options': runtime['runtime_options'],
                  'write_dirs': context['write_dirs'], 'un_write_dirs': context['un_write_dirs']})
    result = UTBatchWrite(workspace=str(workspace), project=runtime['OUT'], dut=runtime['DUT'], cfg=cfg)._run(**request)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())

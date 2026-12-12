"""Recover a pinned finding acceptance archive from one explicit workspace history commit."""

import argparse
import fcntl
import json
from pathlib import Path
import re
import subprocess

import yaml

from ucagent_act4.finding_acceptance import restore_finding_revision
from ucagent_act4.xiangshan_bundle import safe_path


def restore(workspace, review_dir, commit, fingerprint):
    workspace = workspace.resolve(strict=True)
    review = safe_path(workspace, review_dir)
    if not re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', commit):
        raise ValueError('Select a full workspace history commit ID')
    runtime = safe_path(workspace, '.ucagent')
    history = safe_path(runtime, 'history') / '.git'
    with safe_path(runtime, 'act4-run.lock').open('rb') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        data = json.loads(safe_path(runtime, 'ucagent_info.json').read_bytes())['stage_data']
        head = data[f'act4_finding_plan:{review_dir}']
        pin = next((entry for entry in [head, *head.get('previous', [])] if entry['digest'] == fingerprint), None)
        if not pin:
            raise ValueError('Select a finding plan digest pinned by this workspace')

        def read_blob(name):
            safe_path(workspace, name)
            return subprocess.run(['git', '--git-dir', str(history), 'cat-file', 'blob', f'{commit}:{name}'],
                                  capture_output=True, check=True, timeout=30).stdout

        restore_finding_revision(review, pin, read_blob(review_dir + '/review-accepted.json'), yaml.safe_load(read_blob(pin['path'])))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workspace', type=Path)
    parser.add_argument('review_dir')
    parser.add_argument('commit')
    parser.add_argument('fingerprint')
    args = parser.parse_args()
    try:
        restore(args.workspace, args.review_dir, args.commit, args.fingerprint)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, yaml.YAMLError) as error:
        parser.exit(1, f'Archive not restored: {error}\n')
    print('Authenticated archive restored; stage decisions and validation receipts are unchanged.')

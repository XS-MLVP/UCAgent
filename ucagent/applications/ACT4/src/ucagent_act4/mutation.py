"""Run differential ACT4 self-checks against a constrained Spike instruction fault."""

import json
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import yaml

from .generation_run import clone_source_snapshot, validation_implementations
from .resources import git_text
from .run_config import RunConfigLoader
from .xiangshan_bundle import execute, safe_path, sha256

INJECTOR = Path(__file__).with_name('spike_mutation.cc')
OPERANDS = {'bits': 'insn.bits()'}
for selector in ('rs1', 'rs2', 'rvc_rs1', 'rvc_rs2', 'rvc_rs1s', 'rvc_rs2s'):
    OPERANDS[selector] = f'state->XPR[insn.{selector}()]'
    OPERANDS[selector.replace('rs', 'fs')] = f'state->FPR[insn.{selector}()].v[0]'


def mutation_basis(base, drafts, get_value):
    """Bind the experiment to the split, accepted inputs, validator bytes and fault plan."""
    from .checkers.act4_mutation_checker import ACT4MutationChecker

    plan = safe_path(base, 'mutation/plan.yaml')
    receipts = {}
    for name, key in [('native-validation', f'act4_native_validation:{base}/native-validation'),
                      ('asset-validation', f'act4_asset_checklist:{base}/asset-validation:receipt'),
                      ('asset-inputs', f'act4_generation_run:{base}/asset-inputs')]:
        receipts[name] = sha256(safe_path(base, f'{name}/receipt.json'))
        if receipts[name] != get_value(key, None):
            raise ValueError(f'{name}/receipt.json is not current; repeat its validation before injecting faults')
    return {'patches': {draft['label']: draft['sha256'] for draft in drafts},
            'plan': sha256(plan) if plan.exists() else None, 'injector': sha256(INJECTOR),
            'validators': validation_implementations(ACT4MutationChecker, run_mutations, clone_source_snapshot, execute),
            'asset_plan': sha256(safe_path(base, 'asset_checklist.yaml')), 'receipts': receipts}


def verified_mutations(base, drafts, get_value):
    """Reject stale, altered or unaccepted experiments before completion and publication."""
    directory = safe_path(base, 'mutation')
    receipt = safe_path(directory, 'receipt.json')
    digest = sha256(receipt) if receipt.is_file() else None
    if not digest or digest != get_value(f'act4_mutation:{directory}', None):
        raise ValueError('Missing or changed mutation/receipt.json; run validate_pr_mutations for this split')
    data = json.loads(receipt.read_bytes())
    if data['basis'] != mutation_basis(base, drafts, get_value) or set(data['prs']) != set(data['basis']['patches']):
        raise ValueError('Mutation inputs or PRs changed; repeat validate_pr_mutations')
    for name, expected in data['logs'].items():
        if sha256(safe_path(directory, name)) != expected:
            raise ValueError(f'Mutation evidence changed: {name}; repeat validate_pr_mutations')
    return data['prs'], digest


def read_mutation_plan(base, required, configs):
    """Accept only declarative predicates and supported effects, never commands or test identities."""
    path = safe_path(base, 'mutation/plan.yaml')
    if not required and not path.exists():
        return {}
    if not path.is_file():
        raise ValueError(f'Create mutation/plan.yaml for {sorted(required)}')
    plan = yaml.load(path.read_bytes(), Loader=RunConfigLoader)
    if (not isinstance(plan, dict) or set(plan) != {'prs'} or not isinstance(plan['prs'], dict)
            or set(plan['prs']) != required):
        raise ValueError(f'mutation/plan.yaml: prs must cover exactly {sorted(required)}')
    for label, entry in plan['prs'].items():
        if (not isinstance(entry, dict) or set(entry) != {'config', 'faults'} or entry['config'] not in configs
                or not re.fullmatch(r'config/spike/[\w.-]+/test_config\.yaml', entry['config'])
                or not isinstance(entry['faults'], list) or not 1 <= len(entry['faults']) <= 8):
            raise ValueError(f'{label}: select one validated Spike config and 1–8 faults; check validation_configs')
        seen = set()
        for index, fault in enumerate(entry['faults'], 1):
            location = f'{label} fault {index}'
            if (not isinstance(fault, dict) or set(fault) != {'instruction', 'field', 'mask', 'value', 'effect', 'reason'}
                    or not isinstance(fault['instruction'], str) or not re.fullmatch('[a-z][a-z0-9_]{0,63}', fault['instruction'])
                    or not isinstance(fault['field'], str) or fault['field'] not in OPERANDS
                    or fault['effect'] not in ('skip', 'illegal', 'flip_rd', 'flip_fd')
                    or not isinstance(fault['reason'], str) or not re.fullmatch(r'[^\x00-\x1f<>`\[\]]{1,240}', fault['reason'].strip())
                    or fault['reason'] != fault['reason'].strip()):
                raise ValueError(f'{location}: specify instruction, field, mask, value, effect and a short plain-text reason')
            mask, value = fault['mask'], fault['value']
            if (type(mask) is not int or type(value) is not int or not 0 <= value <= mask < 2**64 or value & ~mask):
                raise ValueError(f'{location}: use unsigned 64-bit integers with no value bits outside mask')
            identity = (fault['instruction'], fault['field'], mask, value, fault['effect'])
            if identity in seen:
                raise ValueError(f'{location}: duplicate fault')
            seen.add(identity)
    return plan['prs']


def self_check(result, text, spec):
    """Require one ACT self-check verdict, a consistent exit and a real injection for each kill."""
    summary = re.search(r'RVCP-SUMMARY: TEST (\w+) - Test File "([^"\n]+)"', text)
    hit = re.search(r'^ACT4-INJECT pc=(0x[\da-f]{1,16}) operand=(0x[\da-f]{1,16})$', text, re.MULTILINE)
    if not summary or text.count('RVCP-SUMMARY:') != 1 or text.count('ACT4-INJECT') != int(bool(hit)):
        raise ValueError('Expected one ACT self-check summary and at most one first activation')
    if hit and (not spec or hit.start() >= summary.start() or int(hit[2], 16) & spec['mask'] != spec['value']):
        raise ValueError('Unexpected activation, operand or injection after verdict')
    outcome, test = summary.groups()
    if outcome == 'PASSED' and result['status'] == 'passed' and result.get('exit_code') == 0:
        verdict = 'passed'
    elif outcome == 'FAILED' and hit and result['status'] == 'failed' and result.get('exit_code') == 1:
        verdict = 'failed'
    else:
        raise ValueError(f'Invalid control or mutant result: {outcome}, exit={result.get("exit_code")}; not a detection')
    row = {'result': verdict, 'test': test, 'activation': list(hit.groups()) if hit else None}
    if verdict == 'failed':
        diagnostics = text[summary.end():]
        info = re.search(r'^RVCP: Test Info: "([\w.:,; /+=()-]{1,200})"$', diagnostics, re.MULTILINE)
        mismatch = re.search(r'^RVCP: Bad Value: +(?P<actual>0x[\da-fA-F]{1,32})\n'
                             r'RVCP: Expected Value: +(?P<expected>0x[\da-fA-F]{1,32})$', diagnostics, re.MULTILINE)
        if info:
            row['test_info'] = info[1]
        if mismatch:
            row['mismatch'] = mismatch.groupdict()
    return row


def run_mutations(baseline, original_files, draft, native, plan, directory, environment, deadline, track, logs):
    """Build two isolated suites and execute identical clean and faulty models on each frozen ELF set."""
    label, config = draft['label'], plan['config']
    index = native['basis']['validation_configs'].index(config)
    results = native['prs'][label]['results'] if native['prs'] else native['results']
    jobs = {row['name']: row['argv'] for row in results if 'argv' in row and row['status'] == 'passed'}
    build, run = jobs[f'build_{index}'], jobs[f'run_{index}']
    options = shlex.split(re.sub(r'\{debug:[^}]*\}', '', run[2]))
    if (build[:3] != ['make', 'elfs', f'CONFIG_FILES={config}'] or run[-1] != f'work_native/{Path(config).parent.name}/elfs'
            or not options or options[0] != 'spike'
            or any(not re.fullmatch(r'--(?:isa|instructions|priv|pmpregions|pmpgranularity)=[\w.]+', option)
                   for option in options[1:])):
        raise ValueError(f'{label}: choose a native spike run_cmd.txt without wrappers or extra plugins')
    env = {name: value for name, value in environment.items()
           if name not in {'PYTHONPATH', 'VIRTUAL_ENV'} and not name.startswith(('GIT_', 'ITGEN', 'UCAGENT'))}
    binary = shutil.which('spike', path=env['PATH'])
    if not binary:
        raise ValueError(f'{label}: prepare Spike with matching extension headers and a C++17 compiler')
    spike = Path(binary).resolve()
    include = spike.parent.parent / 'include'
    if not (include / 'riscv/extension.h').is_file():
        raise ValueError(f'{label}: missing Spike headers at {include}; prepare the same Spike build with headers')
    directory.mkdir(parents=True, exist_ok=True)

    def command(name, argv, cwd, *, model=False):
        """Record bounded command evidence under the PR, sharing one cancellation and timeout budget."""
        remaining = int(deadline - time.monotonic())
        if remaining < 1:
            raise ValueError(f'{label}/{name}: mutation deadline exceeded')
        log = safe_path(directory, name + '.log')
        result = execute(argv, cwd, log, remaining, track, env=env)
        logs[f'{label}/{log.name}'] = sha256(log)
        if result['status'] != 'passed' and not (model and result['status'] == 'failed'):
            raise ValueError(f'{label}/{log.name}: {result["status"]}; inspect the command log before retrying')
        return result, log

    record = {'config': config, 'build': build, 'model': options, 'spike_sha256': sha256(spike), 'faults': []}
    with tempfile.TemporaryDirectory(prefix='act4-mutation-') as temp:
        root = Path(temp)
        extensions = {}
        for number, spec in enumerate(plan['faults'], 1):
            opcode = spec['instruction']
            extension = root / f'fault-{number}.so'
            command(f'compile-{number}', ['c++', '-std=c++17', '-fPIC', '-shared', f'-I{include}',
                    f'-DOPCODE={opcode}', f'-DOPCODE_MATCH=MATCH_{opcode.upper()}', f'-DOPCODE_MASK=MASK_{opcode.upper()}',
                    f'-DOPERAND={OPERANDS[spec["field"]]}', f'-DTRIGGER_MASK={spec["mask"]}ULL',
                    f'-DTRIGGER_VALUE={spec["value"]}ULL', f'-DFAULT_{spec["effect"].upper()}', str(INJECTOR),
                    '-o', str(extension)], root)
            extensions[number] = extension
            record['faults'].append({'spec': spec, 'extension_sha256': sha256(extension)})
        for side in ('baseline', 'candidate'):
            checkout = root / side
            clone_source_snapshot(baseline, checkout, directory, deadline, track, baseline_files=original_files)
            if side == 'candidate':
                git_text(checkout, 'add', '--all')
                subprocess.run(['git', 'apply', '--index', '--whitespace=nowarn', '-'], cwd=checkout,
                               input=draft['patch'], check=True, capture_output=True, timeout=60, env=env)
            env.update(MISE_TRUSTED_CONFIG_PATHS=str(checkout), MISE_CEILING_PATHS=str(root))
            for name in (config, str(Path(config).with_name('run_cmd.txt'))):
                if sha256(safe_path(checkout, name)) != native['basis']['configs'][name]:
                    raise ValueError(f'{label}: {name} differs between the two builds')
            if safe_path(checkout, run[-1]).exists():
                raise ValueError(f'{label}: refuse prebuilt ELFs in {run[-1]}')
            command(f'{side}-build', build, checkout)
            elf_dir = safe_path(checkout, run[-1])
            elfs = [safe_path(checkout, path.relative_to(checkout).as_posix()) for path in sorted(elf_dir.rglob('*.elf'))]
            if not elfs:
                raise ValueError(f'{label}: no {side} ELFs; cannot prove a detection')
            record[side] = []
            for number in range(len(extensions) + 1):
                args = [str(spike), *options[1:]]
                rows = record[side]
                if number:
                    fault = record['faults'][number - 1]
                    rows = fault[side] = []
                    if sha256(extensions[number]) != fault['extension_sha256']:
                        raise ValueError(f'{label}: fault library changed')
                    args += [f'--extlib={extensions[number]}', '--extension=act4mutation']
                for position, elf in enumerate(elfs):
                    digest = sha256(elf)
                    result, log = command(f'{side}-{number}-{position}', [*args, str(elf)], root, model=True)
                    try:
                        if log.stat().st_size > 8 * 1024 * 1024:
                            raise ValueError('Spike self-check output exceeded 8 MiB; inspect the run')
                        row = self_check(result, log.read_text(errors='replace'), fault['spec'] if number else None)
                    except ValueError as error:
                        raise ValueError(f'{label}/{log.name} ({elf.name}): {error}') from error
                    if (sha256(elf) != digest or (number and (digest, row['test']) !=
                            (record[side][position]['sha256'], record[side][position]['test']))):
                        raise ValueError(f'{label}: {elf.name} or test identity changed between runs')
                    rows.append({**row, 'elf': elf.relative_to(elf_dir).as_posix(), 'sha256': digest,
                                 'exit_code': result['exit_code'], 'log': f'{label}/{log.name}'})
    if sha256(spike) != record['spike_sha256']:
        raise ValueError(f'{label}: Spike changed during injection')
    for fault in record['faults']:
        old, new = (any(row['result'] == 'failed' for row in fault[side]) for side in ('baseline', 'candidate'))
        if old:
            fault['outcome'] = 'already_detected' if new else 'regression'
        elif new:
            fault['outcome'] = 'new_detection'
        else:
            fault['outcome'] = 'survived' if any(row['activation'] for row in fault['candidate']) else 'not_triggered'
    return record

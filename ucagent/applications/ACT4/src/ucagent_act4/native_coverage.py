"""Select a compatible Verilator pair and read native ACT covergroup evidence."""

import os
from collections import Counter
from pathlib import Path
import re
import shutil
import time

from .xiangshan_bundle import execute, safe_path, sha256

VERILATOR_OVERRIDES = ('VERILATOR_ROOT', 'VERILATOR_BIN', 'VERILATOR_COVERAGE_BIN')


def detailed_bins(report: Path) -> dict[str, bool]:
    """Read native instance bins and reconcile the leaf counts against every point and group."""
    bins, totals = {}, {}
    count, hits = Counter(), Counter()
    for line in report.read_text(encoding='utf-8').splitlines():
        row = re.fullmatch(r'\s*(\S+?)\s*:\s*[\d.]+%\s*\(\s*(\d+)\s*/\s*(\d+)\s*\)\s*', line)
        if not row:
            continue
        name, hit, total = row[1], int(row[2]), int(row[3])
        parts = name.split('.', 2)
        if name in bins or name in totals or hit > total:
            raise ValueError(f'Invalid or duplicate coverage row {name}')
        if len(parts) < 3:
            totals[name] = (hit, total)
            continue
        if total != 1:
            raise ValueError(f'Invalid leaf denominator for {name}')
        bins[name] = bool(hit)
        for parent in (parts[0], '.'.join(parts[:2])):
            count[parent] += 1
            hits[parent] += hit
    if not bins or set(count) - totals.keys() or any((hits[name], count[name]) != value for name, value in totals.items()):
        raise ValueError('Incomplete detailed group, point or bin rows')
    return bins


def coverage_readbacks(root: Path, jobs: list) -> dict:
    """Index successful, hash-verified native readbacks by target, job and report path."""
    reports = {}
    for job in jobs:
        if job['purpose'] != 'coverage':
            continue
        prefix = job['target'], job['id']
        artifacts = [item for item in job.get('artifacts', []) if item['kind'] == 'coverage'
                     and item['source_path'].endswith('_report.txt')]
        if job['status'] != 'passed' or not artifacts:
            reports[(*prefix, '')] = {'reason': f"{job['status']} job has no usable detailed report"}
            continue
        for artifact in artifacts:
            key = (*prefix, artifact['source_path'])
            path = safe_path(root, artifact['path'])
            if sha256(path) != artifact['sha256']:
                raise ValueError(f'Coverage evidence changed: {artifact["path"]}')
            if key in reports:
                reports[key] = {'reason': 'Ambiguous duplicate report'}
                continue
            try:
                bins = detailed_bins(path)
            except (UnicodeError, ValueError) as error:
                reports[key] = {'reason': str(error)}
            else:
                reports[key] = {'path': artifact['path'], 'sha256': artifact['sha256'], 'bins': bins,
                                'argv': job.get('argv'), 'cwd': job.get('cwd')}
    return reports


def compare_coverage(before: dict, current: dict) -> list[dict]:
    """Distinguish transitions on common bins from changes to the set of measured bins."""
    rows = []
    for key in sorted(before.keys() | current.keys()):
        baseline = before.get(key, {'reason': 'Missing baseline report'})
        candidate = current.get(key, {'reason': 'Missing candidate report'})
        row = dict(zip(('target', 'job', 'report'), key))
        rows.append(row)
        if 'bins' not in baseline or 'bins' not in candidate:
            row.update(status='unverified', reason=' / '.join(item['reason'] for item in (baseline, candidate) if 'reason' in item))
            continue
        if (baseline['argv'], baseline['cwd']) != (candidate['argv'], candidate['cwd']):
            row.update(status='unverified', reason='Coverage command or working directory changed')
            continue
        previous, observed = baseline['bins'], candidate['bins']
        common = previous.keys() & observed.keys()
        changes = {'lost': sorted(name for name in common if previous[name] and not observed[name]),
                   'gained': sorted(name for name in common if observed[name] and not previous[name]),
                   'added': sorted(observed.keys() - previous.keys()), 'removed': sorted(previous.keys() - observed.keys())}
        row.update(status='compared', before=baseline['path'], after=candidate['path'], common=len(common),
                   counts={kind: len(names) for kind, names in changes.items()}, bins=changes)
    return rows


def select_verilator(directory, environment, deadline, process_started=None):
    """Probe compiler and reader together; never mix a user installation with a system tool."""
    flags = {"verilator": ["--coverage-user", "--coverage-merge-instances", "--coverage-max-bins", "8192"],
             "verilator_coverage": ["--report", "hierarchy", "--filter-type", "covergroup"]}
    store = Path.home() / ".local/share/ucagent/act4/tools"
    candidates = [Path(part) for part in environment["PATH"].split(os.pathsep) if Path(part).is_absolute()]
    if store.is_dir() and not store.is_symlink() and store.stat().st_uid == os.getuid():
        candidates.extend(path for path in sorted(store.glob("verilator-*/bin"), reverse=True)
                          if not path.is_symlink() and not path.parent.is_symlink() and path.parent.stat().st_uid == os.getuid())
    logs = {}
    for index, folder in enumerate(dict.fromkeys(path.resolve() for path in candidates)):
        if not all(shutil.which(name, path=str(folder)) for name in flags):
            continue
        pair = {}
        env = {key: value for key, value in environment.items() if key not in VERILATOR_OVERRIDES}
        env['PATH'] = str(folder) + os.pathsep + env['PATH']
        for name, args in flags.items():
            remaining = int(deadline - time.monotonic())
            if remaining < 1:
                return {}, logs
            binary = folder / name
            log = directory / f"probe-{name}-{index}.log"
            result = execute([str(binary), *args, "--version"], directory, log, min(20, remaining), process_started, env=env)
            logs[log.name] = sha256(log)
            version = re.search(r"(?m)^Verilator (\d+\.\d+)\b", log.read_text(errors="replace"))
            if result["status"] != "passed" or not version:
                break
            pair[name] = {"status": "ready", "command": name, "version": version[1], "executable": str(binary),
                          "executable_sha256": sha256(binary), "probe_log": log.name}
            backend = folder / (name + "_bin")
            if backend.is_file():
                pair[name]['backend_sha256'] = sha256(backend)
        if len(pair) == len(flags) and len({tool['version'] for tool in pair.values()}) == 1:
            return pair, logs
    return {}, logs


def covergroup_counts(report: Path) -> dict:
    """Return nonvacuous group counts, excluding nested points and individual bins."""
    groups = {}
    for line in report.read_text(errors='replace').splitlines():
        row = re.fullmatch(r'\s*(\S+::\w+_cg)\s*:\s*[\d.]+%\s*\(\s*(\d+)\s*/\s*(\d+)\s*\)\s*', line)
        if row:
            hit, total = int(row[2]), int(row[3])
            if hit > total or row[1] in groups:
                raise ValueError(f'Invalid or duplicate covergroup count in {report.name}: {line.strip()}')
            if total:
                groups[row[1]] = {"hit": hit, "total": total}
    return groups


def measure_config(checkout, directory, index, config, suites, run):
    """Collect independent fresh suite databases and preserve readback or compiler diagnostics."""
    name = f"coverage_{index}"
    work = f"work_native_cov_{index}"
    if safe_path(checkout, work).exists():
        raise ValueError(f"Coverage WORKDIR must be fresh: {work}")
    record = run(name, ['make', 'coverage', f'CONFIG_FILES={config}', f'EXTENSIONS={",".join(suites)}',
                        'EXCLUDE_EXTENSIONS=', 'COVERAGE_SIMULATOR=verilator', f'WORKDIR={work}', 'DEBUG=True'], checkout)
    record.update(config=config, outputs={}, readbacks={})
    root = safe_path(checkout, f'{work}/{Path(config).parent.name}/coverage')
    if record['status'] != 'passed':
        for number, path in enumerate(sorted(root.glob('**/dat_work/verilator.log'))):
            source = safe_path(checkout, path.relative_to(checkout).as_posix())
            saved = directory / f'{name}-verilator-{number}.log'
            shutil.copyfile(source, saved)
            record['outputs'][saved.name] = sha256(saved)
        record['reason'] = 'Inspect the native command and retained Verilator diagnostics; repair suite source errors before revalidation.'
        return record
    groups = {}
    found = set()
    for number, path in enumerate(sorted(root.glob('*/*/*.dat'))):
        if path.stem not in suites or path.parent.name != path.stem:
            continue
        source = safe_path(checkout, path.relative_to(checkout).as_posix())
        if not source.stat().st_size:
            record.update(status='failed', reason=f'Empty coverage database: {source.name}')
            return record
        saved = directory / f'{name}-{number}-{source.name}'
        shutil.copyfile(source, saved)
        record['outputs'][saved.name] = sha256(saved)
        result = run(f'{name}-readback-{number}', ['verilator_coverage', '--report', 'hierarchy', '--filter-type', 'covergroup', str(saved)], checkout)
        report = directory / result['log']
        record['outputs'][report.name] = result['sha256']
        try:
            measured = covergroup_counts(report) if result['status'] == 'passed' else {}
        except ValueError as error:
            record.update(status='failed', reason=str(error))
            return record
        if not measured:
            record.update(status='failed', reason=f'No readable covergroup bins in {report.name}')
            return record
        if path.stem in record['readbacks']:
            record.update(status='failed', reason=f'Ambiguous coverage databases for {path.stem}')
            return record
        record['readbacks'][path.stem] = report.name
        groups[saved.name] = measured
        found.add(path.stem)
    expected = {path.stem for path in root.glob('*/*/*.tracelist') if path.stem in suites}
    if not found or expected - found:
        record.update(status='failed', reason=f'No fresh native coverage database for: {sorted(expected - found or set(suites))}')
    record['groups_by_database'] = groups
    return record

"""Bind generation work to audited findings and inspect behavior within individual native testcases."""

from fnmatch import fnmatchcase
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

import yaml

from .run_config import run_settings
from .xiangshan_bundle import safe_path, sha256


def instruction_sequence(source: str, label: str, steps: list[str]) -> bool:
    """Match ordered instruction/macro lines in one labeled block, never labels, data, or comments."""
    source = re.sub(r"/\*.*?\*/", " ", source, flags=re.S)
    lines = []
    guards = {}
    active = []
    macro_depth = 0
    for number, raw in enumerate(source.replace("\\\n", " ").splitlines()):
        directive = re.match(r"^\s*#\s*(if|ifdef|ifndef|else|elif|endif)\b(.*)", raw)
        if directive:
            keyword, expr = directive.groups()
            literal = expr.split("//")[0].strip().strip("() ")
            if keyword.startswith("if"):
                guards[number] = 0
                active.append((number, keyword == "if" and literal == "1", keyword == "if" and literal == "0"))
            elif active:
                group, taken, _ = active.pop()
                if keyword == "endif":
                    del guards[group]
                else:
                    guards[group] += 1
                    active.append((group, taken or keyword == "else" or literal == "1", taken or (keyword == "elif" and literal == "0")))
            continue
        if not any(disabled for _, _, disabled in active):
            line = raw.split("#", 1)[0].split("//", 1)[0].strip()
            if re.match(r"^\.macro\b", line):
                macro_depth += 1
            elif re.match(r"^\.endm\b", line):
                macro_depth = max(0, macro_depth - 1)
            elif not macro_depth and line:
                lines.append((line, guards.copy()))
    starts = [index for index, (line, _) in enumerate(lines) if line == label + ":"]
    if len(starts) != 1:
        return False
    states = {(0, tuple(lines[starts[0]][1].items()))}
    for line, conditions in lines[starts[0] + 1:]:
        if re.match(r"^[\w.$]+:", line) or re.match(r"^\.(?:section|pushsection|popsection|data|text|endm)\b", line):
            break
        states = {(index, tuple((group, arm) for group, arm in branch if group in conditions)) for index, branch in states}
        for index, branch in tuple(states):
            if not line.startswith(".") and all(conditions[group] == arm for group, arm in branch) and fnmatchcase(" ".join(line.split()), steps[index]):
                if index + 1 == len(steps):
                    return True
                states.add((index + 1, tuple(conditions.items())))
    return False


def _plan_terms(contracts, items):
    basis, checks, artifacts = {}, {}, {}
    for identity, contract in contracts.items():
        item = items[contract['item']]
        basis[identity] = {'contract': contract, 'item': {key: item[key] for key in ('area', 'action', 'scope')}}
        checks[identity] = sorted({json.dumps(command, sort_keys=True) for command in item['checks']})
        artifacts[identity] = sorted(item['artifacts'])
    return basis, checks, artifacts


def finding_parameter_pair(finding):
    """Require an explicit audit decision on independently configurable boolean consumers."""
    pair = finding.get('parameter_pair')
    if not isinstance(pair, list) or (pair and (len(pair) != 2 or not all(
            isinstance(name, str) and re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*', name) for name in pair) or pair[0] == pair[1])):
        raise ValueError(f"{finding['id']}: specify parameter_pair: [] or two distinct independent boolean parameter names, controlling parameter first")
    return pair


def _parameter_commands(identity, pair, probe, item):
    if (not isinstance(probe, dict) or set(probe) != {'parameters', 'on_off', 'off_on'} or probe['parameters'] != pair
            or not all(isinstance(probe[key], str) and re.fullmatch(r'[\w.-]{1,80}', probe[key]) for key in ('on_off', 'off_on'))
            or probe['on_off'] == probe['off_on']):
        raise ValueError(f'{identity}: parameter_probe requires parameters: {pair} and distinct on_off/off_on observation tokens')
    commands = {}
    signature = None
    for key, values in [('on_off', ('true', 'false')), ('off_on', ('false', 'true'))]:
        suffix = [f'{name}={value}' for name, value in zip(pair, values, strict=True)]
        matches = [(index, check) for index, check in enumerate(item['checks']) if check['argv'][-2:] == suffix]
        if len(matches) != 1:
            raise ValueError(f"{identity}: add exactly one {item['id']} check ending in {' '.join(suffix)}; equal-valued configurations cannot distinguish these parameters")
        index, check = matches[0]
        command = (check['argv'][:-2], check['cwd'], sorted(check['inputs']))
        consumers = {os.path.relpath(path, check['cwd']) for path in set(check['inputs']) & set(item['artifacts']) if path.startswith('riscv-arch-test/')}
        if (not command[0] or (signature is not None and signature != command)
                or not consumers.intersection(os.path.normpath(arg) for arg in command[0])
                or any(arg.partition('=')[0] in pair for arg in command[0])):
            raise ValueError(f'{identity}: use the same probe command, cwd and inputs for both cases; pass the native consumer path and include it in both inputs and item artifacts')
        signature = command
        commands[f"{item['id']}-{index}"] = (identity, probe[key])
    return commands


def _revision_bytes(audit, basis):
    return json.dumps([audit, basis], sort_keys=True).encode()


def _archive_path(review, fingerprint):
    if not re.fullmatch(r'[0-9a-f]{64}', fingerprint):
        raise ValueError('Invalid finding acceptance archive fingerprint')
    return safe_path(review, f'finding-revisions/{fingerprint}.json')


def _archive(review, content):
    fingerprint = hashlib.sha256(content).hexdigest()
    path = _archive_path(review, fingerprint)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent) as stream:
        stream.write(content)
        stream.flush()
        try:
            os.link(stream.name, path)
        except FileExistsError:
            if sha256(path) != fingerprint:
                raise ValueError(f'Restore the authenticated finding acceptance archive: {path.name}')


def _read_archive(review, fingerprint):
    path = _archive_path(review, fingerprint)
    content = path.read_bytes() if path.is_file() else b''
    if hashlib.sha256(content).hexdigest() != fingerprint or not content:
        raise ValueError(f'Missing or changed finding acceptance archive {path.name}; ask the operator to restore the matching accepted audit and plan from workspace history')
    return content


def restore_finding_revision(review, frozen, audit_content, plan):
    """Restore only archive bytes authenticated by an existing plan pin; never change a stage decision."""
    audit = hashlib.sha256(audit_content).hexdigest()
    basis, checks, artifacts = _plan_terms(plan['finding_checks'], {item['id']: item for item in plan['items']})
    revision = _revision_bytes(audit, basis)
    if (hashlib.sha256(revision).hexdigest() != frozen['digest']
            or any(checks.get(identity) != commands for identity, commands in frozen['checks'].items())
            or ('artifacts' in frozen and artifacts != frozen['artifacts'])):
        raise ValueError('Historical audit, plan criteria or commands do not match the frozen finding acceptance')
    _archive(review, audit_content)
    _archive(review, revision)


def _reconcile_revision(checker, review_dir, content, basis, checks, artifacts, verify, freeze):
    review = safe_path(Path(checker.workspace), review_dir)
    audit = hashlib.sha256(content).hexdigest()
    revision = _revision_bytes(audit, basis)
    signature = hashlib.sha256(revision).hexdigest()
    key = f'act4_finding_plan:{review_dir}'
    frozen = checker.smanager_get_value(key, None)
    history = []
    if frozen is not None:
        history = frozen.get('previous', [])
        for entry in [*history, frozen]:
            previous_audit, previous_basis = json.loads(_read_archive(review, entry['digest']))
            _read_archive(review, previous_audit)
            if entry is not frozen and previous_audit == audit:
                raise ValueError('Cannot reactivate a superseded finding acceptance audit; use the current formal review')
        if signature != frozen['digest']:
            if audit == previous_audit:
                raise ValueError('Finding acceptance changed after planning; restore the accepted criteria before verification')
            if verify:
                raise ValueError('Complete plan_missing_capabilities for the current accepted audit before verification')
            for identity, old in previous_basis.items():
                current = basis.get(identity, {})
                contract = current.get('contract', {})
                if (current.get('item') != old['item'] or any(contract.get(key) != old['contract'][key] for key in ('item', 'kind'))
                        or ('parameter_probe' in old['contract'] and contract.get('parameter_probe') != old['contract']['parameter_probe'])
                        or any(value not in contract[key] for key in ('configs', 'cases') for value in old['contract'][key])):
                    raise ValueError(f'{identity}: restore the accepted item, scope, configurations and same-case witnesses in the revised plan')
            history = [*history, {key: value for key, value in frozen.items() if key != 'previous'}]
        if any(set(required) - set(checks.get(identity, [])) for identity, required in frozen['checks'].items()):
            raise ValueError('Restore the accepted finding checks; add new checks without removing the originals')
        for identity, required in frozen.get('artifacts', {}).items():
            if missing := set(required) - set(artifacts.get(identity, [])):
                raise ValueError(f'{identity}: restore the accepted artifacts: {sorted(missing)}')
    elif verify:
        raise ValueError('Complete plan_missing_capabilities before verification')
    if freeze and (not frozen or frozen['digest'] != signature or frozen['checks'] != checks or frozen.get('artifacts') != artifacts):
        _archive(review, content)
        _archive(review, revision)
        checker.smanager_set_value(key, {'digest': signature, 'path': checker.plan_file, 'checks': checks, 'artifacts': artifacts, 'previous': history})


def check_finding_plan(checker, plan: dict, review_dir: str, verify: bool, freeze: bool) -> tuple[dict, dict, dict]:
    """Freeze per-finding acceptance at plan completion and recheck the current native sources thereafter."""
    workspace = Path(checker.workspace).resolve()
    review = safe_path(workspace, review_dir)
    snapshot = safe_path(review, "review-accepted.json")
    state = checker.smanager_get_value(f"act4_review:{review_dir}:{checker.suite}", {})
    audit_content = snapshot.read_bytes() if snapshot.is_file() else b""
    if not audit_content or hashlib.sha256(audit_content).hexdigest() != state.get("audit_snapshot"):
        raise ValueError("Use the accepted audit before planning finding checks")
    findings = {item['id']: finding_parameter_pair(item) for item in json.loads(audit_content)['review']['findings'] if item['classification'] != 'not_a_defect'}
    contracts = plan.get("finding_checks")
    if not isinstance(contracts, dict) or set(contracts) != set(findings):
        raise ValueError(f"finding_checks must cover the exact accepted non-dismissed finding IDs: {sorted(findings)}")
    items = {item["id"]: item for item in plan["items"]}
    hashes = {}
    sources = {}
    dedicated = set()
    native = None
    if verify and contracts:
        native = yaml.safe_load(safe_path(review.parent, "asset_contract.yaml").read_bytes())
        if not isinstance(native, dict) or native.get("suite") != checker.suite:
            raise ValueError("Verify finding checks against this suite's native asset_contract.yaml")
    partial = (run_settings(getattr(checker, "cfg", None)) or {}).get("accepted_partial_findings", [])
    unmet = {}
    probes = {}
    for identity, contract in contracts.items():
        pair = findings[identity]
        fields = {'item', 'kind', 'configs', 'cases'} | ({'parameter_probe'} if pair else set())
        if not isinstance(contract, dict) or set(contract) != fields:
            raise ValueError(f"{identity}: specify finding check fields {sorted(fields)}")
        item = items.get(contract["item"])
        kind, cases, configs = contract["kind"], contract["cases"], contract["configs"]
        if not item or kind not in {"behavior", "artifact", "execution"} or not isinstance(cases, list) or (kind == "behavior") != bool(cases):
            raise ValueError(f"{identity}: bind an existing plan item and supply same-case witnesses for behavior only")
        if pair:
            selected = _parameter_commands(identity, pair, contract['parameter_probe'], item)
            if probes.keys() & selected.keys():
                raise ValueError(f'{identity}: use dedicated parameter probe commands for each finding')
            probes.update(selected)
        if (item["area"] in {"stimulus", "observation", "generator"} and item["action"] == "generate" and kind != "behavior"):
            raise ValueError(f"{identity}: generated stimulus or observation requires a behavioral witness")
        if (not isinstance(configs, list) or not all(isinstance(name, str) and re.fullmatch(r"config/[\w-]+/[\w.-]+/test_config\.yaml", name) for name in configs)
                or len(set(configs)) != len(configs) or (not configs and kind != "artifact")):
            raise ValueError(f"{identity}: name the applicable configurations")
        if native is not None and set(configs) - set(native.get("validation_configs", [])):
            raise ValueError(f"{identity}: configuration is not in asset_contract.validation_configs: {configs}")
        if item["action"] not in {"reuse", "generate", "external_input"} or (kind == "behavior" and item["action"] == "external_input"):
            raise ValueError(f"{identity}: do not exclude locally generatable behavior")
        if kind != "behavior":
            if contract["item"] in dedicated:
                raise ValueError(f"{identity}: use a dedicated {kind} acceptance item and check its specific result")
            dedicated.add(contract["item"])
        for case in cases:
            if not isinstance(case, dict) or set(case) != {"source", "label", "stimulus", "observation"}:
                raise ValueError(f"{identity}: case requires source, label, stimulus and observation")
            path = safe_path(workspace, case["source"])
            label = case["label"]
            if not path.is_relative_to(workspace / "riscv-arch-test/tests") or path.suffix != ".S" or not isinstance(label, str) or not re.fullmatch(r"[A-Za-z_.$][\w.$]*", label):
                raise ValueError(f"{identity}: select a native generated tests/*.S file and exact testcase label")
            if native is not None and path.parent.name not in native.get("native_suites", [checker.suite]):
                raise ValueError(f"{identity}: select a test belonging to an accepted native suite")
            for field in ("stimulus", "observation"):
                if not isinstance(case[field], list) or not case[field] or not all(isinstance(step, str) and re.fullmatch(r"[A-Za-z_][\w.]*([ (][^:#\n]*)?", step) for step in case[field]):
                    raise ValueError(f"{identity}: {field} needs ordered mnemonic or macro patterns with literal operation names")
            if verify:
                if path not in sources:
                    if not path.is_file():
                        unmet.setdefault(identity, f"Regenerate missing {case['source']}")
                        continue
                    content = path.read_bytes()
                    sources[path] = content.decode("utf-8")
                    hashes[case["source"]] = hashlib.sha256(content).hexdigest()
                steps = case["stimulus"] + case["observation"]
                if not instruction_sequence(sources[path], label, steps):
                    unmet.setdefault(identity, f"Repair the generator and regenerate {case['source']}:{label}; expected in order: {steps}")
    _reconcile_revision(checker, review_dir, audit_content, *_plan_terms(contracts, items), verify, freeze)
    if unmet:
        unresolved = set(unmet) - set(partial)
        if unresolved:
            raise ValueError("; ".join(f"{identity}: {unmet[identity]}" for identity in sorted(unresolved)[:12]))
    return hashes, unmet, probes


def check_finding_closure(findings: list[dict], missing: dict) -> None:
    """Allow a missing witness only for an explicitly open disposition, never fixed or dismissed."""
    pending = {item["id"] for item in findings if item["status"] in {"deferred", "not_fixed"}}
    if set(missing) - pending:
        raise ValueError(f"Missing behavioral witnesses cannot be reported as closed: {sorted(set(missing) - pending)}")


def finding_outcome(findings: list[dict]) -> dict:
    """Summarize accepted dispositions without interpreting successful execution as complete scope."""
    pending = [item for item in findings if item["status"] in {"deferred", "not_fixed"}]
    external = [item["id"] for item in pending if item["blocker"]["stop_reason"] == "external_dependency"]
    return {"finding_scope": "partial" if pending else "complete", "local_pending": [item["id"] for item in pending if item["id"] not in external],
            "external_pending": external, "fixed": sum(item["status"] == "fixed" for item in findings)}

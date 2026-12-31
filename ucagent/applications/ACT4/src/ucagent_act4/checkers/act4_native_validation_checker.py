"""Run native ACT consumers in an isolated contribution-only checkout with verified receipts."""

import json
import hashlib
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
import re

import yaml
from jsonschema import SchemaError, ValidationError

from .act4_environment_checker import ACT4EnvironmentChecker
from ..coverage_closure import closure_summary, verify_native_bins
from ..environment import prepared_environment
from ..generation_assets import contribution_path_allowed, validate_native_assets
from ..generation_inputs import native_plan_path, read_generation_inputs
from ..native_ctp import uses_ctpgen, validate_ctp_scope
from ..native_coverage import measure_config
from ..pr_plan import build_prs
from ..pr_series import sync_drafts
from ..resources import clone_local, git_text
from ..generation_run import clone_source_snapshot, import_receipt, permission_diagnostic, render_report_section, replace_snapshot_file, reviewed_generation, validation_implementations
from ..run_config import run_settings
from .act4_asset_checklist_checker import source_state, udb_parameter_names
from ..xiangshan_bundle import execute, safe_path, sha256, write_json


class ACT4NativeValidationChecker(ACT4EnvironmentChecker):
    """Prove regeneration, native CTP consumption, lint, and selected DUT-config execution."""

    def __init__(self, suite: str, kind: str, input_dir: str, contract_file: str, manifest_file: str,
                 output_dir: str, environment_dir: str, act4_root: str = "riscv-arch-test",
                 final_report: str | None = None, cfg=None):
        """Keep preparation settings lightweight and defer all subprocesses until explicit Check."""
        super().__init__(environment_dir, cfg=cfg)
        self.cfg = cfg
        native_plan_path(suite, kind)
        self.suite, self.kind, self.input_dir = suite, kind, input_dir
        self.contract_file, self.manifest_file, self.output_dir = contract_file, manifest_file, output_dir
        self.act4_root = act4_root
        self.final_report = final_report

    def do_check(self, is_complete=False, action="", timeout=3600, **kwargs):
        """Validate on explicit request; ordinary Check/Complete verifies current, tool-created evidence."""
        try:
            if kwargs or action not in {"", "validate"} or (is_complete and action) or (self.final_report and action):
                raise ValueError('Use Check(stage_args={"action":"validate"}); Complete only verifies receipts')
            if type(timeout) is not int or not 1 <= timeout <= 86400 or self.stage_manager is None:
                raise ValueError("Use an active stage and an integer timeout in 1..86400")
            workspace = Path(self.workspace).resolve()
            root = safe_path(workspace, self.act4_root)
            settings = run_settings(getattr(self, "cfg", None))
            imported = import_receipt(workspace, settings, self.smanager_get_value) if settings else None
            review = reviewed_generation(workspace, settings, self.smanager_get_value) if settings else None
            closure = review.get('coverage_closure') if review else None
            if review:
                base = safe_path(workspace, f"{settings['output']}/intermediate/{self.suite}")
                if not closure or closure['status'] not in {'closed', 'limited', 'unverified'}:
                    raise ValueError('Collect the current coverage summary in review_repair, including any limitations')
                for row in closure['reports']:
                    for artifact in (row['before'], row['after']):
                        if artifact and sha256(safe_path(base / 'review', artifact['path'])) != artifact['sha256']:
                            raise ValueError(f"Coverage report changed: {artifact['path']}; return to review_repair")
            input_baseline = safe_path(workspace, imported["repositories"]["act4"]["baseline"]) if imported else None
            inputs = safe_path(workspace, self.input_dir)
            prepared = read_generation_inputs(inputs, self.smanager_get_value)
            if (prepared["suite"], prepared["kind"], prepared["act4"]["path"]) != (self.suite, self.kind, str(root)):
                raise ValueError("Validate the same suite, generation kind and checkout as the prepared inputs")
            contract_file = safe_path(workspace, self.contract_file)
            contract = yaml.safe_load(contract_file.read_text(encoding="utf-8"))
            assets = validate_native_assets(root, inputs, self.suite, self.kind, contract_file, "assets")
            manifest_path = safe_path(workspace, self.manifest_file)
            manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
            if not isinstance(manifest, dict) or manifest.get("baseline", {}).get("git_head") != prepared["act4"]["head"]:
                raise ValueError("The contribution manifest must use the prepared ACT Git baseline")
            contribution = manifest.get("contribution_set")
            if (not isinstance(contribution, list) or (not contribution and not imported) or any(not isinstance(name, str) for name in contribution)
                    or len(contribution) != len(set(contribution))):
                raise ValueError("Provide a nonempty, unique contribution_set in the file manifest")
            sources = {}
            for name in contribution:
                source = safe_path(workspace, name)
                relative = source.relative_to(root).as_posix()
                frozen_source = safe_path(input_baseline, relative) if input_baseline else None
                allow_missing = not source.exists() and frozen_source is not None and frozen_source.is_file()
                if not source.exists() and not allow_missing:
                    original = subprocess.run(["git", "-C", str(root), "cat-file", "-e",
                                               f"{prepared['act4']['head']}:{relative}"],
                                              capture_output=True, timeout=30)
                    allow_missing = original.returncode == 0
                if not contribution_path_allowed(root, relative, allow_missing=allow_missing):
                    raise ValueError(f"Not an upstream-trackable source contribution: {name}")
                if self.kind == "unprivileged" and relative not in assets["required_sources"] and not (imported and relative in imported["repositories"]["act4"]["removed"]):
                    if not re.fullmatch(rf"tests/rv(?:32|64)[ie]/{re.escape(self.suite)}/[^/]+\.S", relative):
                        raise ValueError(f"Outside declared instruction assets: {relative}; do not modify framework internals")
                sources[relative] = sha256(source) if source.is_file() else None
                if sources[relative] is None and not allow_missing:
                    raise ValueError(f"A deleted contribution needs its frozen original source: {relative}")
            if imported:
                original = imported["repositories"]["act4"]["baseline_state"]["files"]
                current = source_state(root)["files"]
                changed = {name for name in original.keys() | current.keys() if original.get(name) != current.get(name)}
            else:
                changed = set(git_text(root, "diff", prepared["act4"]["head"], "--name-only").splitlines())
            if changed - sources.keys():
                raise ValueError(f"Tracked changes outside the contribution set: {sorted(changed - sources.keys())[:40]}; include legitimate assets or resolve unintended writes")
            baseline_sources = {}
            for name in (set(assets["required_sources"]) | set(assets["ctp_dependencies"])) - sources.keys():
                if input_baseline:
                    original_path = safe_path(input_baseline, name)
                    if not original_path.is_file() or sha256(original_path) != sha256(safe_path(root, name)):
                        raise ValueError(f"Contribution set omits a new or modified native asset: {name}")
                    baseline_sources[name] = sha256(original_path)
                    continue
                previous = subprocess.run(["git", "-C", str(root), "show", f"{prepared['act4']['head']}:{name}"],
                                          capture_output=True, timeout=30)
                if previous.returncode or hashlib.sha256(previous.stdout).hexdigest() != sha256(safe_path(root, name)):
                    raise ValueError(f"Contribution set omits a new or modified native asset: {name}")
                baseline_sources[name] = sha256(safe_path(root, name))
            configs = contract.get("validation_configs")
            if (not isinstance(configs, list) or not configs or any(not isinstance(name, str) for name in configs)
                    or len(set(configs)) != len(configs)):
                raise ValueError("Declare distinct native validation_configs; include relevant CI compiler/XLEN combinations")
            config_sources = {}
            for name in configs:
                if not name.startswith("config/") or not name.endswith("/test_config.yaml"):
                    raise ValueError(f"Select an existing native test_config.yaml, not a private adapter: {name}")
                for dependency in (name, str(Path(name).parent / "run_cmd.txt")):
                    if input_baseline:
                        original_path = safe_path(input_baseline, dependency)
                        if original_path.is_file():
                            if sha256(original_path) != sha256(safe_path(root, dependency)):
                                raise ValueError(f"Keep selected input config unchanged; generate a distinct native configuration: {dependency}")
                        elif dependency not in sources:
                            raise ValueError(f"New native config dependency must be declared and contributed: {dependency}")
                        config_sources[dependency] = sha256(safe_path(root, dependency))
                        continue
                    previous = subprocess.run(["git", "-C", str(root), "show", f"{prepared['act4']['head']}:{dependency}"],
                                              capture_output=True, timeout=30)
                    if previous.returncode:
                        if dependency not in sources:
                            raise ValueError(f"New native config dependency must be declared and contributed: {dependency}")
                    elif hashlib.sha256(previous.stdout).hexdigest() != sha256(safe_path(root, dependency)):
                        raise ValueError(f"Keep pinned config unchanged; generate a distinct native configuration: {dependency}")
                    config_sources[dependency] = sha256(safe_path(root, dependency))
            directory = safe_path(workspace, self.output_dir)
            directory.mkdir(parents=True, exist_ok=True)
            key = f"act4_native_validation:{directory}"
            receipt = directory / "receipt.json"
            environment_dir = safe_path(workspace, self.environment_dir)
            environment = prepared_environment(environment_dir, self.smanager_get_value)
            basis = {"sources": sources, "contract_sha256": sha256(contract_file),
                     **({'audit_snapshot': review['audit_snapshot'],
                         'coverage_sha256': hashlib.sha256(json.dumps(closure, sort_keys=True).encode()).hexdigest()} if review else {}),
                     "validators": validation_implementations(ACT4NativeValidationChecker, udb_parameter_names, validate_native_assets,
                         clone_source_snapshot, read_generation_inputs, measure_config, verify_native_bins, validate_ctp_scope, execute, prepared_environment, build_prs),
                     "input_receipt": sha256(inputs / "receipt.json"), "head": prepared["act4"]["head"],
                     "baseline_sources": baseline_sources, "configs": config_sources,
                     "environment_receipt": sha256(environment_dir / "receipt.json"),
                     "source_modes": {name: stat.S_IMODE(safe_path(root, name).stat().st_mode) if value is not None else None for name, value in sources.items()}}
            drafts = []
            if review and set(review['changed_paths']) != changed:
                raise ValueError('Reviewed paths do not match the imported source changes; return to review_repair')
            if review and review['changed_paths']:
                drafts, _ = build_prs(base, review, input_baseline, safe_path(base, 'review-results/changes.patch'),
                                      sources=sources, modes=basis['source_modes'])
            basis['pr_patches'] = {draft['label']: draft['sha256'] for draft in drafts}
            basis['pr_issues'] = {draft['label']: sorted(draft['issues']) for draft in drafts}
            if drafts:
                dirty = git_text(input_baseline, 'status', '--porcelain', '--untracked-files=all')
                basis['pr_base'] = 'imported' if dirty or imported.get('local_inputs') else 'upstream'
                basis['validation_configs'] = configs
            if action == "validate":
                self.smanager_set_value(key, None)
                self._cancelled = False
                data = {"schema_version": 4, "basis": basis, "results": [], "prs": {}, "validation_complete": False,
                        "asset_completeness": "complete", "source_limitations": list(prepared["limitations"]),
                        "submission_requirements": ["Real maintainer review", "SPDX/licensing review", "Contributor DCO sign-off and cryptographic commit signature"],
                        "non_claims": ["No DUT certification or 100% coverage claim", "Selected native configs only; not all upstream CI jobs"]}
                if closure:
                    data['coverage_closure'] = closure_summary(closure)
                    data['submission_requirements'].append('For test changes, confirm intended bin hits and passing tests on Sail and another model')
                write_json(receipt, {**data, "results": [{"name": "validation_attempt", "status": "incomplete",
                                                         "reason": "No completed receipt for this validation attempt"}]})
                deadline = time.monotonic() + timeout

                def validate_one(temporary, directory, record, draft, assets):
                    """Exercise the same native consumers in a fresh snapshot for each independent patch and the union."""
                    results = record['results']
                    checkout = Path(temporary) / "act4"

                    if input_baseline:
                        clone_source_snapshot(input_baseline, checkout, directory, deadline, self._track,
                                              baseline_files=imported["repositories"]["act4"]["baseline_state"]["files"])
                    else:
                        clone_local(root, checkout, directory, deadline, self._track)
                        git_text(checkout, "checkout", "--detach", basis["head"])
                    if draft:
                        git_text(checkout, 'add', '--all')
                        if basis['pr_base'] == 'upstream' and git_text(checkout, 'write-tree') != git_text(checkout, 'rev-parse', f"{basis['head']}^{{tree}}"):
                            raise ValueError(f"{draft['label']}: restore the clean upstream base before validation")
                        applied = subprocess.run(['git', 'apply', '--index', '--whitespace=nowarn', '-'], cwd=checkout, input=draft['patch'],
                                                 capture_output=True, timeout=60,
                                                 env={key: value for key, value in os.environ.items() if not key.startswith('GIT_')})
                        if applied.returncode:
                            raise ValueError(f"{draft['label']} failed on the imported baseline: {applied.stderr.decode(errors='replace')[:500]}")
                        try:
                            assets = validate_native_assets(checkout, inputs, self.suite, self.kind, contract_file, 'assets',
                                                            baseline=input_baseline if len(drafts) > 1 else None)
                        except PermissionError:
                            raise
                        except (OSError, ValueError, yaml.YAMLError, ValidationError) as error:
                            log = safe_path(directory, 'asset_preflight.log')
                            reason = str(error).replace(f'{checkout}/', '')[:2000]
                            log.write_text(reason, encoding='utf-8')
                            record['preflight_passed'] = False
                            results.append({'name': 'asset_preflight', 'status': 'failed', 'reason': reason,
                                            'log': log.name, 'sha256': sha256(log)})
                            return
                    else:
                        for name in sources:
                            target = safe_path(checkout, name)
                            replace_snapshot_file(safe_path(root, name) if sources[name] is not None else None, target)
                    git_text(checkout, "add", "--all")
                    submitted_tree = git_text(checkout, 'write-tree')
                    clean_env = {name: value for name, value in environment.items()
                                 if name not in {"PYTHONPATH", "VIRTUAL_ENV"} and not name.startswith(("ITGEN", "UCAGENT"))}
                    clean_env["PATH"] = ":".join(part for part in clean_env.get("PATH", "").split(":")
                                                if not Path(part).is_relative_to(root))
                    clean_env["MISE_TRUSTED_CONFIG_PATHS"] = str(checkout)
                    clean_env["MISE_CEILING_PATHS"] = str(checkout.parent)
                    selected = draft['paths'] if draft else sources
                    hook_sources = [name for name in selected if sources[name] is not None] or assets["required_sources"]
                    commands = [
                        ("source_hooks", ["mise", "exec", "--", "prek", "run", "--files", *hook_sources], checkout),
                        ("regeneration", ["make", "tests", f"EXTENSIONS={','.join(assets['native_suites'])}", "EXCLUDE_EXTENSIONS=", "WORKDIR=work_native"], checkout),
                    ]
                    if assets["parameters"]["status"] == "required":
                        query = ['udb', 'list', 'parameters', '-f', 'json']
                        if uses_ctpgen(checkout):
                            commands.append(('udb_parameters', ['mise', 'exec', '--', 'uv', 'run', *query], checkout))
                        else:
                            commands.append(('udb_parameters', ['bundle', 'exec', *query], safe_path(checkout, 'framework/src/act/data')))

                    def run(name, argv, cwd):
                        """Execute within the shared time budget, binding both output streams when required."""
                        log = safe_path(directory, f"{name}.log")
                        stderr = safe_path(directory, "udb_parameters.stderr.log") if name == "udb_parameters" else None
                        build = next((result for result in results if result["name"] == name.replace("run_", "build_")), None)
                        if time.monotonic() >= deadline or self._cancelled:
                            result = {"status": "timeout", "reason": "Native validation deadline exceeded or execution cancelled"}
                            log.write_text(result["reason"], encoding="utf-8")
                            if stderr:
                                stderr.write_bytes(b"")
                        elif name.startswith("run_") and build and build["status"] != "passed":
                            result = {"status": "unavailable" if build["status"] == "unavailable" else "failed",
                                      "reason": f"No run after {build['name']}={build['status']}"}
                            log.write_text(result["reason"], encoding="utf-8")
                        elif name.startswith("run_") and not list(safe_path(checkout, argv[-1]).rglob("*.elf")):
                            result = {"status": "failed", "reason": "Zero final ELFs selected; a vacuous run is not a pass"}
                            log.write_text(result["reason"], encoding="utf-8")
                        else:
                            result = execute(argv, cwd, log, max(1, int(deadline - time.monotonic())), self._track, env=clean_env,
                                             **({"stderr_log": stderr} if stderr else {}))
                        if stderr:
                            result.update(stderr_log=stderr.name, stderr_sha256=sha256(stderr))
                        return {"name": name, **result, "log": log.name, "sha256": sha256(log)}

                    for name, argv, cwd in commands:
                        result = run(name, argv, cwd)
                        results.append(result)
                        if name == "source_hooks":
                            modified = git_text(checkout, "diff", "--name-only", submitted_tree).splitlines()
                            if modified:
                                result.update(status="failed", reason="Apply hook changes to the contribution sources", files=modified[:40])
                        if result["status"] == "passed" and name == "regeneration":
                            changed = git_text(checkout, "diff", "--name-only", submitted_tree, "--", "tests", "coverpoints")
                            untracked = git_text(checkout, "ls-files", "--others", "--exclude-standard", "--", "tests", "coverpoints")
                            if changed or untracked:
                                result.update(status="failed", reason="Commit native regenerated files with their generators",
                                              changed=changed.splitlines()[:40], untracked=untracked.splitlines()[:40])
                        if result["status"] == "passed" and name == "udb_parameters":
                            try:
                                unknown = set(assets["parameters"]["names"]) - udb_parameter_names(directory / result["log"])
                                if unknown:
                                    raise ValueError(f"Unknown UDB parameters: {sorted(unknown)}")
                            except ValueError as error:
                                result.update(status="failed", reason=f"Invalid UDB query output: {error}")
                        if result['status'] != 'passed':
                            break
                    else:
                        try:
                            validate_ctp_scope(checkout, self.suite, self.kind, assets, contract['ctp_sources'],
                                               inputs / 'published-norm-rules.json', directory, run, results)
                        except PermissionError:
                            raise
                        except (ValueError, OSError, subprocess.SubprocessError) as error:
                            log = safe_path(directory, 'ctp_scope.log')
                            log.write_text(str(error)[:2000], encoding='utf-8')
                            results.append({'name': 'ctp_scope', 'status': 'failed', 'reason': str(error)[:2000],
                                            'log': log.name, 'sha256': sha256(log)})

                    def check_integrity():
                        """Reject native consumers that change the submitted source tree."""
                        modified = git_text(checkout, 'diff', '--name-only', submitted_tree).splitlines()
                        if modified:
                            results.append({'name': 'source_integrity', 'status': 'failed', 'reason': 'Native validation changed tracked sources', 'files': modified[:40]})

                    if all(item['status'] == 'passed' for item in results):
                        check_integrity()
                    record['preflight_passed'] = all(item['status'] == 'passed' for item in results)
                    if record['preflight_passed']:
                        tools = json.loads((environment_dir / 'receipt.json').read_bytes())['tools']
                        for index, config in enumerate(configs):
                            run_command = safe_path(checkout, str(Path(config).parent / 'run_cmd.txt')).read_text().strip()
                            if not run_command:
                                raise ValueError(f'Selected config has no native run_cmd.txt: {config}')
                            results.append(run(f'build_{index}', ['make', 'elfs', f'CONFIG_FILES={config}',
                                f"EXTENSIONS={','.join(assets['native_suites'])}", 'EXCLUDE_EXTENSIONS=', 'WORKDIR=work_native', 'DEBUG=True'], checkout))
                            elf_dir = f'work_native/{Path(config).parent.name}/elfs'
                            results.append(run(f'run_{index}', [sys.executable, 'run_tests.py', run_command, elf_dir], checkout))
                        for index, config in enumerate(configs):
                            if not config.startswith('config/sail/'):
                                continue
                            if not all(tools.get(tool, {}).get('status') == 'ready' for tool in ('verilator', 'verilator_coverage')):
                                results.append({'name': f'coverage_{index}', 'config': config, 'status': 'coverage_unavailable',
                                                'reason': f'{config}: no compatible Verilator pair; prepare the tools and revalidate. No measured bins.'})
                                continue
                            measured = measure_config(checkout, directory, index, config, assets['native_suites'], run)
                            results.append(measured)
                            if closure and measured['status'] == 'passed':
                                issues = draft['issues'] if draft and len(drafts) > 1 else None
                                expected = {Path(row['report']).name.removesuffix('_report.txt') for row in closure['reports']
                                            if row['config'] == config}
                                measured['bin_checks'] = {suite: {'status': 'unverified', 'reason': 'No matching native readback'}
                                                          for suite in sorted(expected - measured['readbacks'].keys())}
                                try:
                                    for suite, filename in measured['readbacks'].items():
                                        measured['bin_checks'][suite] = verify_native_bins(
                                            base / 'review', closure, config, suite, safe_path(directory, filename), issues)
                                except (ValueError, OSError) as error:
                                    measured.update(status='failed', reason=f'Invalid coverage evidence: {error}')
                        check_integrity()
                for draft in [None, *(drafts if len(drafts) > 1 else [])]:
                    label = draft['label'] if draft else ''
                    logs = safe_path(directory, label) if label else directory
                    logs.mkdir(exist_ok=True)
                    record = data['prs'].setdefault(label, {'results': []}) if label else data
                    try:
                        with tempfile.TemporaryDirectory(prefix='act4-native-') as temporary:
                            validate_one(temporary, logs, record, drafts[0] if len(drafts) == 1 else draft, assets)
                    except PermissionError:
                        raise
                    except (OSError, ValueError, subprocess.SubprocessError, yaml.YAMLError, ValidationError) as error:
                        if not label:
                            raise
                        raise ValueError(f'{label}: {error}; keep dependent changes together in pr-series/plan.yaml') from error
                    data['source_limitations'].extend(f"{label}: {item['reason']}" if label else item['reason']
                                                      for item in record['results'] if item['status'] == 'coverage_unavailable')
                    if any(item['status'] not in {'passed', 'coverage_unavailable'} for item in record['results']):
                        break
                else:
                    data['validation_complete'] = True
                if closure:
                    summary = data['coverage_closure']
                    reviewed = {row['config'] for row in closure['reports'] if (row['config'] or '').startswith('config/sail/')}
                    missing = sorted(reviewed - set(configs))
                    if missing:
                        data['source_limitations'].append(f'Reviewed configs outside native validation: {missing}')
                    checks = [(label, row['config'], suite, check['status'])
                              for label, record in [('Combined', data), *data['prs'].items()] for row in record['results']
                              for suite, check in row.get('bin_checks', {}).items() if check['status'] != 'compared']
                    for label, config, suite, status in checks[:5]:
                        data['source_limitations'].append(f'{label}: {config}/{suite} bin comparison {status}; see native-validation/receipt.json')
                    if closure['gaps'] or any(status == 'limited' for *_, status in checks):
                        summary['status'] = 'limited'
                    elif checks or missing or not reviewed or not data['validation_complete'] or any(
                            row['status'] == 'coverage_unavailable' for record in [data, *data['prs'].values()] for row in record['results']):
                        summary['status'] = 'unverified'
                    if summary['status'] != 'closed':
                        data['source_limitations'].append(f"Change coverage: {summary['status']}; check intended bins before submission. See review/final-accepted.json and native-validation/receipt.json.")
                write_json(receipt, data)
                self.smanager_set_value(key, sha256(receipt))
            if not receipt.is_file() or self.smanager_get_value(key, None) != sha256(receipt):
                raise ValueError('Run Check(stage_args={"action":"validate"}); hand-written success markers are not evidence')
            data = json.loads(receipt.read_text(encoding="utf-8"))
            if data.get("schema_version") != 4:
                raise ValueError('Run Check(stage_args={"action":"validate"}) to record current native command and output evidence')
            if data["basis"] != basis:
                raise ValueError("Contribution/configuration changed; validate the current contribution set and PR split again")
            for label, record in [('', data), *data['prs'].items()]:
                logs = safe_path(directory, label) if label else directory
                for result in record['results']:
                    if 'log' in result and sha256(safe_path(logs, result['log'])) != result['sha256']:
                        raise ValueError(f"Native execution log changed: {label}/{result['name']}")
                    if 'stderr_log' in result and sha256(safe_path(logs, result['stderr_log'])) != result['stderr_sha256']:
                        raise ValueError(f"Native stderr log changed: {label}/{result['stderr_log']}")
                    for filename, digest in result.get('outputs', {}).items():
                        if sha256(safe_path(logs, filename)) != digest:
                            raise ValueError(f"Native evidence changed: {label}/{filename}")
                failures = [result for result in record['results'] if result['status'] not in {'passed', 'coverage_unavailable'}]
                if failures:
                    break
            if failures:
                details = [{key: str(item[key])[:500] for key in ("name", "status", "reason", "log", "stderr_log", "files", "changed", "untracked") if key in item}
                           for item in failures[:8]]
                repair = failures[0]
                log = (repair.get("stderr_log") if repair.get("exit_code") != 0 else None) or repair.get("log", "receipt.json")
                if repair['name'].startswith('coverage_'):
                    log = next((name for name in repair.get('outputs', {}) if name.endswith('.log')), log)
                advice = ("Repair the selected suite's plan, rule mapping, parameter table, chapter include, or CTP tool."
                          if repair["name"].startswith("ctp_") else "Repair the named native input or tool.")
                if not record['preflight_passed']:
                    advice += ' No ELF build, model run or coverage measurement was started.'
                if label:
                    log = f'{label}/{log}'
                    advice = ('Check this standalone PR for missing prerequisites; regroup the scenario, rule mapping, '
                              'coverage, generator call, definition and regression in pr-series/plan.yaml. '
                              'Export shared-file edits from the original baseline, not another PR. ' + advice)
                scope = f'{label} ' if label else ''
                return False, {"error_code": "act4_native_validation", "error": f"Native validation failed: {scope}{', '.join(item['name'] for item in failures)}",
                               "artifact": f"{self.output_dir}/{log}", "observed": details, "failure_key": f"{scope}{repair['name']}:{repair['status']}",
                               "location": log, "progress_requires_check": repair['status'] == 'unavailable' or repair['name'] == 'udb_parameters',
                               "next_action": f'Read {log}. {advice} Then Check(stage_args={{"action":"validate"}}).'}
            if not data['validation_complete'] or set(data['prs']) != (set(basis['pr_patches']) if len(drafts) > 1 else set()):
                raise ValueError('Missing standalone PR evidence; validate the current split')
            if review and not self.final_report:
                sync_drafts(base.parent.parent, drafts, prepare=action == 'validate')
            if self.final_report:
                expected = {"asset_completeness": data["asset_completeness"], "validation_complete": data["validation_complete"],
                            "limitations": [result["name"] for result in data["results"] if result["status"] != "passed"],
                            "source_limitations": data["source_limitations"], "submission_requirements": data["submission_requirements"]}
                if closure:
                    expected['coverage_closure'] = data['coverage_closure']
                block = '```yaml\n' + yaml.safe_dump({'generation_result': expected}, allow_unicode=True) + '```'
                text = render_report_section(safe_path(workspace, self.final_report), 'generation_result', block)
                summaries = []
                for block in re.findall(r"(?ms)^```yaml\s*\n(.*?)^```\s*$", text):
                    candidate = yaml.safe_load(block)
                    if isinstance(candidate, dict) and "generation_result" in candidate:
                        summaries.append(candidate["generation_result"])
                if summaries != [expected]:
                    raise ValueError(f"Final report must contain one generation_result YAML block matching actual evidence: {expected}")
            return True, {"asset_completeness": data["asset_completeness"], "validation_complete": data["validation_complete"],
                          **({'coverage_closure': data['coverage_closure']} if closure else {}),
                          "limitations": [result for result in data["results"] if result["status"] != "passed"],
                          "source_limitations": data["source_limitations"],
                          "submission_requirements": data["submission_requirements"], "receipt": str(receipt)}
        except PermissionError as error:
            return False, permission_diagnostic(error, self.output_dir, 'validate_native_contribution')
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, yaml.YAMLError, SchemaError, ValidationError) as error:
            return False, {"error_code": "act4_native_validation", "error": str(error)[:2000], "artifact": self.output_dir,
                           "next_action": 'Read the named native log, repair contribution sources or prepare the missing tool, then Check(stage_args={"action":"validate"}). Keep missing tools and human submission requirements separate from asset completeness.'}

"""Independent unit, design and upstream findings for an authenticated observation."""

from pathlib import Path
from toffee_ut.workspace.paths import direct_path, local_path, digest

from ..validation import fingerprint
from .premise import verify_premise
from .coverage import _top_ports


def verify_path(workspace, project, dut, run, case, binding, companions, files):
    """Check both windows on the same immutable FST, and pin the path cited by the operator.

    A path match is a necessary condition. This is not whole-SoC simulation.
    """
    if not companions or not all(x.path in companions for x in (binding.producer, binding.consumer)):
        raise ValueError('Bind both path endpoints to registered companion RTL')
    lines = {}
    anchors = []
    for ref in (binding.producer, *binding.links, binding.consumer):
        if ref.path not in set(companions) | set(case['signed_rtl']):
            raise ValueError('Unregistered path citation')
        if ref.path not in lines:
            f = direct_path(local_path(workspace, ref.path))
            if digest(f) != files[ref.path]['sha256']:
                raise ValueError('Interface revision changed')
            lines[ref.path] = f.read_text(encoding='utf-8').splitlines()
        if (
            ref.line > len(lines[ref.path])
            or lines[ref.path][ref.line - 1].strip() != ref.quote
            or ref.quote.startswith(('//', '/*', '*'))
        ):
            raise ValueError('Path citations require exact non-comment RTL lines')
        anchors.append(dict(**ref.model_dump(), sha256=files[ref.path]['sha256']))
    cfg = binding.condition
    test = verify_premise(workspace, project, dut, run, case, cfg)
    local = case['premise_check']
    for field in ('first_failure', 'replay_signature', 'provenance', 'context_sha256', 'wave_sha256'):
        if local.get(field) != test.get(field):
            raise ValueError('Different trace or first failure in path check')
    pins = {}
    gaps = list(test['gaps'])
    if local.get('event') != test.get('event') or not test.get('event'):
        gaps.append('no_unique_shared_event')
    # Check the signal declarations separately from the upstream assumption.
    tops = [p for p in case['signed_rtl'] if Path(p).stem == dut]
    if len(tops) != 1:
        gaps.append('missing_or_ambiguous_signed_top')
    else:
        path = tops[0]
        f = direct_path(local_path(workspace, path))
        if digest(f) != files[path]['sha256']:
            raise ValueError('Changed top RTL')
        text = f.read_text(encoding='utf-8')
        ll = text.splitlines()
        ports, err = _top_ports(text, dut)
        if err:
            gaps.append(err)
        if not err and test.get('event'):
            waveform = case['evidence_context']['clock_data']
            needed = {cfg.reset, cfg.valid, *cfg.event, *(r.pin for r in cfg.requires)}
            if cfg.ready:
                needed.add(cfg.ready)
            for name in sorted(needed):
                port = ports.get(name)
                if (
                    not port
                    or port['direction'] != waveform['directions'].get(name)
                    or port['width'] != waveform['widths'].get(name)
                ):
                    gaps.append('port_mismatch:' + name)
                    continue
                n = port['declaration']
                pins[name] = dict(
                    path=path,
                    line=n,
                    quote=ll[n - 1].strip(),
                    direction=port['direction'],
                    width=port['width'],
                )
    status = 'unresolved' if gaps else test['status']
    return dict(
        status=status,
        gaps=gaps,
        anchors=anchors,
        pins=pins,
        check=test,
        kind='necessary_path_conditions',
        conditions_sha256=fingerprint(binding.model_dump()),
    )


def _reachability(row):
    route = row.get('path_check')
    if route:
        state = {'observed': 'compatible_only', 'contradicted': 'path_conflict', 'unresolved': 'unresolved'}[
            route['status']
        ]
        return dict(
            status=state,
            scope='registered_path',
            source=fingerprint(route),
            gaps=route['gaps'],
            samples=route['check']['samples'],
        )
    pred = row.get('premise_check', {})
    if pred.get('scope') == 'integration':
        return dict(
            status='unresolved',
            scope='hypothesis_only',
            observed=pred.get('status'),
            gaps=['no_registered_endpoints'],
            samples=pred.get('samples', []),
        )
    return dict(status='not_checked', gaps=['no_registered_path'])


def domains(facts, plan, claim, cases, decision):
    """Do not convert a unit counterexample into a system failure, or vice versa."""
    scope = plan.claim_scopes.get(claim.claim_id, 'unit')
    paths = {k: _reachability(v) for k, v in cases.items()}
    local = {
        k: row['premise_check']['status']
        for k, row in cases.items()
        if row.get('premise_check', {}).get('scope') == 'unit'
    }
    states = {x['status'] for x in paths.values()}
    state = next(iter(states)) if len(states) == 1 else 'mixed' if states else 'not_checked'
    design = {'status': 'not_established'}
    if plan.intent_supplement:
        design = dict(
            status='corroborated_deviation'
            if decision['assurance']['status'] == 'supported'
            else 'unresolved',
            parent=facts['intent_evidence']['previous_evidence'],
            design_revision=plan.intent_supplement.design.revision,
            clarification_revision=plan.intent_supplement.clarification.revision,
        )
    elif decision['mechanism']['status'] == 'established' and decision['violation'] == 'inconclusive':
        design['status'] = 'needs_independent_sources'
    return dict(
        unit=dict(
            violation=decision['violation'] if scope == 'unit' else 'not_assessed',
            prerequisites=local,
            basis=decision.get('basis', 'recorded_contract'),
        ),
        integration=dict(
            violation=decision['violation'] if scope == 'integration' else 'not_assessed',
            reachability=state,
            cases=paths,
            system_observation='not_measured_by_unit_trace',
        ),
        design_intent=design,
    )

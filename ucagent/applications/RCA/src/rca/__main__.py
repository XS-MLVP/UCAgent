"""Read historical evidence or coordinate selected operator workspaces."""
import argparse
import sys
import json
from pathlib import Path
from toffee_ut.workspace.paths import direct_path, local_path
from .claim_review import AuditPlan, Review
from .claim_review.independent import freeze
from .decisions import run_audit, join
from .evidence_workflows import bind_plan, reviewer_inputs

from .history import inspect_history
from .portfolio import collect
from .interventions import reconcile


def main():
    """Dispatch explicit read-only evidence queries or selected source validation."""
    if sys.argv[1:2] == ["review"]:
        from .campaign import main as campaign
        return campaign(sys.argv[2:])
    if sys.argv[1:2] == ["launch"]:
        from .intervention.schedule import main as schedule
        return schedule(sys.argv[2:])
    if sys.argv[1:2] == ["probe"]:
        from .intervention.__main__ import main as probe
        return probe(sys.argv[2:])
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        "RCA v1 native workflows: rca review --help, rca probe --help, rca launch --help. "
        "Use --rounds 3 only for a stability study."))
    commands = parser.add_subparsers(dest='command', required=True)
    links = commands.add_parser('links', help='Check section coverage against a signed test inventory')
    links.add_argument('workspace', type=Path)
    links.add_argument('dut')
    links.add_argument('run')
    links.add_argument('sections', type=Path)
    links.add_argument('--project', default='ut_project')
    samples = commands.add_parser('samples', help='Check asserted pin values against a signed native waveform')
    samples.add_argument('workspace', type=Path)
    samples.add_argument('dut')
    samples.add_argument('run')
    samples.add_argument('observation', type=Path)
    samples.add_argument('--project', default='ut_project')
    wave = commands.add_parser('wave', help='Read exact internal and port signals on a signed DUT clock')
    wave.add_argument('workspace', type=Path)
    wave.add_argument('dut')
    wave.add_argument('run')
    wave.add_argument('node')
    wave.add_argument('signals', nargs='+', help='Exact DUT-relative signal paths')
    wave.add_argument('--project', default='ut_project')
    wave.add_argument('--clock', default='clock')
    wave.add_argument('--scope')
    wave.add_argument('--waveform')
    wave.add_argument('--start', type=int, default=0)
    wave.add_argument('--count', type=int, required=True)
    pack = commands.add_parser('packet', help='Extract signed test calls, defaults and waveform samples')
    pack.add_argument('workspace', type=Path)
    pack.add_argument('dut')
    pack.add_argument('run')
    pack.add_argument('nodes', nargs='+')
    pack.add_argument('--project', default='ut_project')
    pack.add_argument('--clock', default='clock')
    pack.add_argument('--required-samples', type=Path, help='Freeze answer-free sites for a blind waveform review')
    pack.add_argument('--source-only', action='store_true')
    pack.add_argument('--plan', help='Attach selected contract clauses, dependencies and signed interface anchors')
    pack.add_argument('--blind', action='store_true', help='Emit fresh line citations and no verdicts')
    refs = commands.add_parser('citations', help='Preflight panel references or verify one locator-only addendum')
    refs.add_argument('packet', type=Path)
    refs.add_argument('opinion', type=Path)
    refs.add_argument('--catalog', type=Path)
    refs.add_argument('--source-root', type=Path)
    remedy = refs.add_mutually_exclusive_group()
    remedy.add_argument('--request', action='store_true')
    remedy.add_argument('--reply', type=Path)
    followups = commands.add_parser('followups', help='List intent evidence gaps from a sealed blind review')
    followups.add_argument('folder', type=Path)
    receipts = commands.add_parser('receipts', help='Verify fixed ABC sessions against frozen v9 packets')
    receipts.add_argument('folder', type=Path)
    receipts.add_argument('--legacy', action='store_true', help='Allow historical conditional C')
    explore = commands.add_parser('explore', help='Investigate frozen split panels without changing signed verdicts')
    explore.add_argument('folder', type=Path)
    explore.add_argument('--source', type=Path, action='append', default=[])
    explore.add_argument('--isolation', type=Path, help='Packet-keyed signed control plans')
    explore.add_argument('--replies', type=Path, help='Packet-keyed independent review responses')
    explore.add_argument('--archive',type=Path,help='Supplement workspace with matching RTL inventory')
    explore.add_argument('--groups',action='store_true',help='Recheck sibling grouping receipts')
    explore.add_argument('--independent', action='store_true', help='Require fixed ABC and count each eligible part independently')
    explore.add_argument('--budget', type=int, default=12)
    upstream = commands.add_parser('upstream', help='Trace candidate producers in a partial SystemVerilog export')
    upstream.add_argument('workspace', type=Path)
    upstream.add_argument('archive', type=Path)
    upstream.add_argument('parent')
    upstream.add_argument('pins', nargs='+')
    upstream.add_argument('--depth', type=int, default=12)
    upstream.add_argument('--downstream', action='store_true', help='Follow DUT outputs to candidate consumers')
    sweep = commands.add_parser('event-sweep', help='Compare keyed events against signed request and response windows')
    sweep.add_argument('workspace', type=Path)
    sweep.add_argument('plan', type=Path)
    sweep.add_argument('destination', type=Path)
    sweep.add_argument('--execute', action='store_true', help='Run missing Picker controls in a separate workspace')
    registration = commands.add_parser('case-contract', help='Register a new authorized CASE before editing')
    registration.add_argument('workspace',type=Path)
    registration.add_argument('dut')
    registration.add_argument('plan')
    registration.add_argument('--project',default='ut_project')
    registration.add_argument('--authorize-fix',action='store_true')
    trial = commands.add_parser('candidate', help='Evaluate a private candidate from authenticated native replays')
    trial.add_argument('workspace', type=Path)
    trial.add_argument('dut')
    trial.add_argument('plan')
    trial.add_argument('--project', default='ut_project')
    trial.add_argument('--action', choices=['check', 'prepare', 'build', 'validate', 'verify'], default='check')
    trial.add_argument('--authorize-fix', action='store_true')
    trial.add_argument('--timeout', type=int, default=3600)
    for action in ('freeze', 'inspect', 'audit', 'decisions'):
        p = commands.add_parser(action)
        p.add_argument('workspace', type=Path)
        p.add_argument('dut')
        p.add_argument('--project', default='ut_project')
        if action == 'decisions':
            p.add_argument('review_id')
            p.add_argument('--validation-plan', action='append', default=[])
            p.add_argument('--source', nargs=2, action='append', default=[],
                           metavar=('WORKSPACE', 'AUDIT_ID'),
                           help='Recheck signed independent evidence for a separate design-intent decision')
            p.add_argument('--progress-source', nargs=2, action='append', default=[],
                           metavar=('BUILD_WORKSPACE', 'AUDIT_ID'),
                           help='Recheck a verified progress proof on this exact invocation')
        else:
            p.add_argument('plan')
        if action == 'audit':
            p.add_argument('review')
            modes=p.add_mutually_exclusive_group()
            modes.add_argument('--publish', action='store_true')
            modes.add_argument('--citations', action='store_true',
                               help='List every citation defect and any unique, exact in-file locator')
    inv = commands.add_parser('investigate', help='Recheck a bounded set of diagnostics and independent audits')
    inv.add_argument('workspace', type=Path)
    inv.add_argument('dut')
    inv.add_argument('review_id')
    inv.add_argument('--project', default='ut_project')
    inv.add_argument('--source', nargs=2, action='append', default=[], metavar=('WORKSPACE', 'AUDIT_ID'))
    inv.add_argument('--control', nargs=2, action='append', default=[], metavar=('WORKSPACE','PLAN'),
                     help='Compare signed same-build interventions on an audited unit event')
    inv.add_argument('--checks', type=Path, help='JSON containing only additional mechanical checks')
    stability = commands.add_parser('stability', help='Compare predeclared cohorts without treating agreement as truth')
    stability.add_argument('manifest', type=Path)
    history = commands.add_parser('history')
    history.add_argument('workspace')
    history.add_argument('evidence')
    history.add_argument('--plan')
    portfolio = commands.add_parser('portfolio')
    portfolio.add_argument('manifest')
    portfolio.add_argument('--execute', action='store_true', help='Run or resume the named validation plans')
    intervention = commands.add_parser('interventions')
    intervention.add_argument('workspace')
    intervention.add_argument('publications', nargs='+')
    args = parser.parse_args()
    try:
        if args.command == 'links':
            from .claim_review.linkage import coverage_report
            result = coverage_report(args.workspace, args.project, args.dut, args.run,
                                     json.loads(args.sections.read_bytes()))
        elif args.command == 'samples':
            from .claim_review.samples import Observation, check_samples
            observation = Observation.model_validate_json(args.observation.read_bytes())
            result = check_samples(args.workspace, args.project, args.dut, args.run, observation)
        elif args.command == 'wave':
            from rca.run_records import archived_run
            from .claim_review.wave_context import signed_wave_context
            run = archived_run(args.workspace.resolve(), args.project, args.run)
            result = signed_wave_context(args.workspace, args.project, args.dut, run, args.node,
                                         waveform=args.waveform, scope=args.scope, clock=args.clock,
                                         signals=args.signals, start=args.start, count=args.count)
        elif args.command == 'packet':
            from .claim_review.packet import blind_material, packet
            if args.required_samples and (not args.blind or args.source_only):
                parser.error('--required-samples requires --blind with waveforms')
            result = packet(args.workspace, args.project, args.dut, args.run, args.nodes,
                            clock=args.clock, waveforms=not args.source_only)
            if args.plan:
                if not args.blind:
                    parser.error('--plan requires --blind')
                from .claim_review.coverage import attach_context
                from .claim_review import inventory
                workspace = args.workspace.resolve()
                path = direct_path(local_path(workspace, args.plan))
                if path.suffix != '.json' or '.ucagent' in path.parts:
                    parser.error('Select a workspace-relative JSON plan')
                plan = AuditPlan.model_validate_json(path.read_bytes())
                facts = inventory(workspace, args.project, args.dut, plan, preparing=True)
            if args.blind:
                result = blind_material(result, workspace=args.workspace)
                if args.plan:
                    result = attach_context(result, workspace, facts)
                if args.required_samples:
                    from .claim_review.samples import bind_sites
                    result = bind_sites(result, json.loads(args.required_samples.read_bytes()))
        elif args.command == 'citations':
            from .claim_review.citations import panel_command
            result = panel_command(args.packet, args.opinion, catalog=args.catalog, root=args.source_root,
                                   request=args.request, reply=args.reply)
        elif args.command == 'followups':
            from .claim_review.intent import blind_followups
            result = blind_followups(args.folder)
        elif args.command == 'receipts':
            from .claim_review.receipts import verify_panel
            result = verify_panel(args.folder, legacy=args.legacy)
        elif args.command == 'upstream':
            from .claim_review.upstream import producers
            result = producers(args.workspace, args.archive, args.parent, args.pins, depth=args.depth,
                               downstream=args.downstream)
        elif args.command == 'event-sweep':
            from .claim_review.probes import EventPlan, sweep_events
            result = sweep_events(args.workspace, args.destination,
                                  EventPlan.model_validate_json(args.plan.read_bytes()), execute=args.execute)
        elif args.command == 'explore':
            from .claim_review.explore import explore
            result = explore(args.folder, args.source, args.budget,
                             independent=args.independent,
                             isolation=json.loads(args.isolation.read_bytes()) if args.isolation else None,
                             replies=json.loads(args.replies.read_bytes()) if args.replies else None)
            if args.archive or args.groups:
                from .claim_review.supplements import discover, group_receipt
                work = args.folder.resolve().parent
                if args.groups:
                    result['groups'] = group_receipt(work / 'group', result['items'], independent=args.independent)
                if args.archive:
                    unit, = {item['dut'] for item in result['items']}
                    result['supplements'] = discover(work, args.archive.resolve(), unit)
        elif args.command == 'case-contract':
            from .candidate import register_case
            result=register_case(args.workspace,args.project,args.dut,args.plan,authorize=args.authorize_fix)
        elif args.command == 'candidate':
            from .candidate import candidate
            result = candidate(args.workspace, args.project, args.dut, args.plan, args.action,
                               authorize=args.authorize_fix, timeout=args.timeout)
        elif args.command == 'freeze':
            path = direct_path(local_path(args.workspace, args.plan))
            result = freeze(args.workspace, args.project, args.dut, AuditPlan.model_validate_json(path.read_bytes()))
        elif args.command == 'inspect':
            result = reviewer_inputs(bind_plan(args.workspace.resolve(), args.project, args.dut, args.plan, 'audit')[1])
        elif args.command == 'audit':
            path = direct_path(local_path(args.workspace, args.review))
            draft = Review.model_validate_json(path.read_bytes())
            if args.citations:
                from .claim_review.citations import review_citations
                work=args.workspace.resolve()
                _,facts,_=bind_plan(work, args.project, args.dut, args.plan, 'audit')
                result=review_citations(work,facts,draft)
            else:
                result=run_audit(args.workspace, args.project, args.dut, args.plan, draft, commit=args.publish)
        elif args.command == 'decisions':
            result = join(args.workspace, args.project, args.dut, args.review_id, args.validation_plan,
                          progress_sources=args.progress_source, evidence_sources=args.source)
        elif args.command == 'stability':
            from .stability import compare_stability
            result = compare_stability(json.loads(args.manifest.read_bytes()))
        elif args.command == 'investigate':
            from .investigation import investigate
            result = investigate(args.workspace, args.project, args.dut, args.review_id,
                                 sources=args.source, checks=json.loads(args.checks.read_bytes()) if args.checks else {},
                                 controls=[(w, json.loads(Path(p).read_bytes())) for w,p in args.control])
        elif args.command == 'history':
            result = inspect_history(args.workspace, args.evidence, args.plan)
        elif args.command == 'interventions':
            result = reconcile(args.workspace, args.publications)
        else:
            result = collect(args.manifest, execute=args.execute)
    except (KeyError, ValueError, TypeError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()

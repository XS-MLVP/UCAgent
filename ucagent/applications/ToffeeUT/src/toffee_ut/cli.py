"""Direct deterministic project commands; no LLM or Skill is required."""

import argparse
import json
from pathlib import Path
from typing import get_args

import yaml

from .checkers.project_audit import StageCheckContext
from .verification_report.summary import summarize
from .failure_review.report_documents import export_case
from .workspace.paths import local_path, write_json
from .workspace.pdf_documents import extract_pdfs
from .workspace.project_setup import check_layout, has_layout, inspect_inputs, scaffold
from .simulation.dut_build import Simulator
from .simulation.pytest_runner import run_tests
from .workspace.spec_sources import capture_source_documents, check_input_selection, record_source_documents
from .checkers.rules import PHASE_MODULE


def main(argv=None):
    """Execute the same implementations exposed through UCAgent tools."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["inspect", "scaffold", "audit", "run", "summary", "export-case", "prepare-review"])
    parser.add_argument("workspace", type=Path)
    parser.add_argument("dut")
    parser.add_argument("--project", default="ut_project")
    parser.add_argument("--mode", choices=["auto", "provided", "derive"])
    parser.add_argument("--document", action="append")
    parser.add_argument("--rtl-dir", action="append")
    parser.add_argument("--native-package")
    parser.add_argument("--report", type=Path, action="append", help="Project-relative report.md for export-case; report or CASE folder for prepare-review")
    parser.add_argument("--markdown-file", type=Path, help="Draft containing kind: issue for a new export-case; omit for a read-only recheck")
    parser.add_argument("--output", type=Path, help="New isolated workspace for prepare-review only")
    parser.add_argument("--review-mode", choices=["reproduce", "fix"], help="Mode of a new review workspace (default: reproduce)")
    parser.add_argument("--phase", default="tests", choices=sorted(PHASE_MODULE))
    parser.add_argument("--target", action="append")
    parser.add_argument("--simulator", choices=get_args(Simulator), help="Backend for run when the native package lacks a static SIMULATOR declaration")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--timeout", type=int, default=1200)
    args = parser.parse_args(argv)
    if args.action == "export-case" and len(args.report or []) != 1:
        parser.error("export-case requires one project-relative --report")
    if args.action == 'prepare-review' and (not args.report or not args.output):
        parser.error('prepare-review requires --report and --output')
    if args.report is not None and args.action not in {"export-case", "prepare-review"}:
        parser.error("--report applies only to export-case and prepare-review")
    if args.output is not None and args.action != 'prepare-review':
        parser.error('--output applies only to prepare-review')
    if args.markdown_file is not None and args.action != 'export-case':
        parser.error('--markdown-file applies only to export-case')
    if args.review_mode and args.action != 'prepare-review':
        parser.error('--review-mode applies only to prepare-review')
    if args.simulator and args.action != 'run':
        parser.error('--simulator applies only to run')
    try:
        if args.action == "inspect":
            root = local_path(args.workspace, args.project, allow_root=True)
            if has_layout(root):
                check_layout(root)
            result = inspect_inputs(args.workspace, args.dut, args.project, args.document, args.rtl_dir, args.mode or "auto")
            sources = capture_source_documents(args.workspace, args.dut, args.project, inventory=result)
            extract_pdfs(args.workspace, root, result, sources)
            record_source_documents(args.workspace, args.dut, args.project, sources, pdf_text=result.get("pdf_text"))
            write_json(local_path(args.workspace, (Path(args.project) / "results/input_inventory.json").as_posix()), result)
        elif args.action == "scaffold":
            result = scaffold(args.workspace, args.dut, args.project, args.native_package)
        elif args.action == "audit":
            result = StageCheckContext(args.workspace, args.project, args.dut, args.phase,
                                       documents=args.document, rtl_dirs=args.rtl_dir, document_mode=args.mode).check()
        elif args.action == "run":
            check_input_selection(args.workspace, args.dut, args.project, args.document, args.rtl_dir, args.mode)
            result = run_tests(args.workspace, args.dut, args.project, args.target, workers=args.workers,
                               timeout=args.timeout, simulator=args.simulator)
        elif args.action == "export-case":
            markdown = args.markdown_file.read_text(encoding='utf-8') if args.markdown_file else None
            result = export_case(args.workspace, args.project, args.dut, args.report[0].as_posix(), markdown)
        elif args.action == 'prepare-review':
            from .failure_review.review_workspace import prepare_review
            result = prepare_review(args.workspace, args.project, args.dut, args.report, args.output, args.review_mode or 'reproduce')
        else:
            result = summarize(args.workspace, args.dut, args.project, documents=args.document,
                               rtl_dirs=args.rtl_dir, document_mode=args.mode)
    except (ValueError, KeyError, TypeError, OSError, yaml.YAMLError) as error:
        parser.exit(2, f"{error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())

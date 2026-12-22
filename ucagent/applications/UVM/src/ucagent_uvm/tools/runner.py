"""Command-line entry point for compiling and simulating a UVM project."""

from argparse import ArgumentParser
import fcntl
from pathlib import Path

from ..utils.description import load_description
from ..utils.runner import RUN_STOP_REQUEST, build_run, diagnose_case, execute_run, prepare_run


def _run_prepared(project: Path, run_dir: Path) -> Path:
    with (run_dir / ".runner.lock").open("a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not (run_dir / "build.json").is_file():
            build_run(project, run_dir, stop_request=run_dir / RUN_STOP_REQUEST)
        return execute_run(run_dir)


def main() -> None:
    parser = ArgumentParser(description="根据 run.yaml 编译并运行 UVM 用例，生成 report.json。")
    parser.add_argument("project", type=Path, help="包含 run.yaml、testbench.yaml 和 testplan.yaml 的目录")
    parser.add_argument("--run-dir", type=Path, help="执行已准备的运行目录")
    parser.add_argument("--diagnose-case", nargs=2, metavar=("CASE_ID", "SEED"), help="诊断指定运行中的单个用例")
    args = parser.parse_args()
    if args.diagnose_case and args.run_dir is None:
        parser.error("--diagnose-case requires --run-dir")
    project = args.project.resolve()
    try:
        run_dir = args.run_dir.resolve() if args.run_dir else prepare_run(project)
        if args.diagnose_case:
            case_id, seed = args.diagnose_case
            print(diagnose_case(run_dir, case_id, int(seed)))
            return
        report = _run_prepared(project, run_dir)
        print(report)
        if args.run_dir is None and load_description(report)["status"] != "passed":
            raise SystemExit(1)
    except (OSError, ValueError) as error:
        parser.exit(2, f"{error}\n")


if __name__ == "__main__":
    main()

"""Prepare an unmodified examples/uart_16550 workspace for live Global cross-module verification."""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
UART_SRC = REPO_ROOT / "examples/uart_16550"

MODULE_FILES = {
    "uart_register_file": ["uart_register_file.sv"],
    "uart_tx": ["uart_tx.sv", "uart_tx_fifo.sv"],
    "uart_rx": ["uart_rx.sv", "uart_rx_fifo.sv"],
}


def prepare_uart_16550(workspace: Path, *, backend: str = "codex") -> Path:
    """Copy unmodified uart_16550 RTL and generate Global launch configs without calling any model."""
    workspace = workspace.resolve()
    if workspace.exists():
        raise FileExistsError(f"Choose a new output directory: {workspace}")
    workspace.mkdir(parents=True)

    design_dir = workspace / "design" / "uart_16550"
    shutil.copytree(UART_SRC, design_dir)

    readme = (UART_SRC / "README.md").read_text(encoding="utf-8")
    for mod, files in MODULE_FILES.items():
        mod_dir = workspace / "modules" / mod / mod
        mod_dir.mkdir(parents=True)
        for fname in files:
            shutil.copyfile(UART_SRC / fname, mod_dir / fname)
        if len(files) > 1:
            (mod_dir / "filelist.txt").write_text("\n".join(files) + "\n", encoding="utf-8")
        (mod_dir / "README.md").write_text(readme, encoding="utf-8")

    common = {"agent": {"backend": {"key_name": backend}, "langfuse": {"enable": False}}}
    ut_cfg = {"common": common, "runtime_options": {"ut_run_seed": 19}}
    launch_cfg = {
        "common": common,
        "management": {
            "workspace_roots": [str(workspace)],
            "target_configs": {"toffee-ut:ut": str(workspace / "ut.yaml")},
            "catalog": {
                "allowed_workflows": [
                    "cross-verify:audit",
                    "toffee-ut:ut",
                    "toffee-ut:incremental",
                ]
            },
        },
    }
    (workspace / "ut.yaml").write_text(yaml.safe_dump(ut_cfg, sort_keys=False), encoding="utf-8")
    (workspace / "launch.yaml").write_text(yaml.safe_dump(launch_cfg, sort_keys=False), encoding="utf-8")

    prompt = f"""请对多模块设计 uart_16550 执行集成前跨模块交叉验证：
1. 对 `{workspace / 'modules' / 'uart_register_file'}` (`uart_register_file`) 与 `{workspace / 'modules' / 'uart_tx'}` (`uart_tx`) 分别独立运行 `toffee-ut:ut`，并设置 `preparation: {{"export_cross_evidence": true}}`。
2. 两侧验收完成后，在 `{design_dir}` (`uart_16550`) 上启动 `cross-verify:audit`（`input_bundles` 的 `inputs/peer_a` 挂载 `uart_register_file` 归档、`inputs/peer_b` 挂载 `uart_tx` 归档，建议 `prefix="ut_project"`, `exclude=["dut/*"]`；若无外部 SoC 拆解产物，Stage 1 会自动调用内置 `pyslang` 兜底生成 `output/topology.json` 并自动识别配对与基线对齐）。结合双方 Spec、env/Mock、测试与 `InspectCrossWaveform` 波形工具按三支柱开展跨模块审计（单模块盲区补漏、顶层结构硬伤直报、既有失败排假）。
3. 若 `output/audit.json` 中 `supplements.peer_a` 或 `supplements.peer_b` 存在可派发的增量发现，对目标模块启动通用 `toffee-ut:incremental`（`source_workspace` 为目标模块源码目录，`input_bundles["inputs/baseline"]` 挂载该模块已验收 UT 归档，建议 `prefix="ut_project", exclude=["dut/*"]`，`inputs["inputs/extra_spec.md"]` 指向 `audit` 产出的对应目标侧补充文档 `output/supplements/peer_a.md` 或 `output/supplements/peer_b.md`），按 4 阶段 Diff-Driven 流程演进 Spec/Env/Tests 并严格区分 RTL 缺陷、增量激励未复现与规格歧义。
4. 完成后汇报 `output/audit.json` 的三支柱发现、高置信顶层结构硬伤（`top_structural_defects`）、最小 IT 清单以及 `incremental-result.json` 的局部验收结论（并明确局部结论与顶层配置可达性保持分离）。
"""
    (workspace / "request.txt").write_text(prompt, encoding="utf-8")
    return workspace


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True, help="New directory to stage uart_16550 inputs")
    parser.add_argument("--backend", default="codex", help="Configured backend key_name for launch.yaml")
    args = parser.parse_args()
    out = prepare_uart_16550(args.workspace, backend=args.backend)
    print(f"Prepared uart_16550 CrossVerify workspace at: {out}")


if __name__ == "__main__":
    main()

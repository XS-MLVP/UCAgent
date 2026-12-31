# CrossVerify Multi-Module Example (`uart_16550`)

This example uses the unmodified multi-module design in [examples/uart_16550](../uart_16550/uart_16550.sv) to demonstrate protocol-agnostic pre-integration cross-module verification across `CrossVerify` and `ToffeeUT`.

## 1. Local end-to-end verification (no LLM credentials required)

From the repository root with the project `.venv` (containing `pyslang`, `picker`, `verilator`, and `uc-toffee`):

```bash
PATH="$PWD/.venv/bin:$PATH" \
  PYTHONPATH="$PWD/ucagent/applications/CrossVerify/src:$PWD/ucagent/applications/ToffeeUT/src" \
  TOFFEE_UT_EXPECTED_SRC="$PWD/ucagent/applications/ToffeeUT/src/toffee_ut" \
  .venv/bin/pytest -v \
  ucagent/applications/CrossVerify/tests/test_topology.py \
  ucagent/applications/CrossVerify/tests/test_cross_verify_workflow.py
```

This runs real Picker+Verilator independent UTs for `uart_register_file` and `uart_tx`, Master `input_bundles` read-only mounting into `cross-verify:audit` (using internal `pyslang` fallback topology elaboration, baseline `input_snapshot` RTL alignment, `InspectCrossWaveform` FST queries + deterministic replay, `top_structural_defect` reporting, and per-target supplements `output/supplements/{peer_a,peer_b}.md`), generic `toffee-ut:incremental` execution (reproducing mid-frame `LCR` truncation on unmodified `uart_tx.sv` while preserving baseline `PASS`), and deterministic zero-LLM reconciliation via `cross_verify.reconcile`.

## 2. Prepare a live Global session

Prepare an isolated input directory offline (does not contact any model backend):

```bash
experiment="$(mktemp -d)"
.venv/bin/python -m examples.CrossVerify.prepare_uart_16550 --workspace "$experiment/uart_16550_cv"
```

Review the generated `request.txt`, `launch.yaml`, and `ut.yaml`, then launch Global only when authorized to use the configured backend:

```bash
(
  cd "$experiment" || exit 1
  "$OLDPWD/.venv/bin/python" "$OLDPWD/ucagent.py" global --root "$experiment/managed" \
    --config "$experiment/uart_16550_cv/launch.yaml" --backend codex --ui none \
    --exit-on-completion --message "$(cat uart_16550_cv/request.txt)"
)
```


# Read an Adder simulation report: from coverage to a failing test

Use four prewritten Adder tests from the repository to read Toffee's `coverage.html`. Follow the screenshots or [check your simulator](#reproduce-report) with the script at the end. To have UCAgent design tests from requirements and deliver a verification report, [connect a model](00_installation.md#3-configure-the-model-backend) and follow the [Global tutorial](first_verification.md).

## 1. Compare pass rate and functional coverage

On **Overview**, compare **Test results** on the left with **Functional coverage** in the middle. All four stimulus categories were hit. Only two produced correct results. **Passing-only coverage** counts hits from passing tests alone, giving 50%. The RTL panel on the right measures different properties.

![Toffee 2.5.0 overview: two passes and two failures, 100% functional coverage and 50% passing-only coverage](adder-overview.png)

## 2. Open a failure

Under **Test results**, click the failure with parameters `[9223372036854775808-0-0]`. Inspect `M-bit63` under **Checks**. The tuple order is `(sum, cout)` and `9223372036854775808` is `2^63`.

![M-bit63 expected (9223372036854775808, 0), observed (0, 1), and hit the bit63 bin](adder-bit63.png)

Return to **Overview** and open the other FAIL to check `M-carry` independently. These were the four outcomes:

| Inputs `(a, b, cin)` | Expected `(sum, cout)` | Actual | Result |
| --- | --- | --- | --- |
| `(100, 200, 0)` | `(300, 0)` | `(300, 0)` | PASS |
| `(100, 200, 1)` | `(301, 0)` | `(301, 0)` | PASS |
| `(2^63, 0, 0)` | `(2^63, 0)` | `(0, 1)` | FAIL |
| `(2^64 - 1, 0, 1)` | `(0, 1)` | `(0, 0)` | FAIL |

## 3. Distinguish the two boundaries in the waveforms {#boundaries}

Where does the expectation come from? `examples/ToffeeUT/adder_cases.py` computes the full `a + b + cin` in Python, takes the low 64 bits for `sum` and shifts the result right by 64 for `cout`. The test reads the outputs after the combinational logic settles. **Truncating the expectation to the current RTL width could hide the defect.**

We used [WaveInfo](../04_case/toffee_ut/waveforms.md) to inspect each failed node's recording. `sum` under `TOP.Adder_top` is only 63 bits wide. Both recordings span timestamps 0 to 1. At time 1 in the window `[0, 2)` we observed:

- `M-bit63`: only `a[63]` was set, with `b = cin = 0`. All bits of `sum` were zero and `cout = 1`. The high bit appeared on the carry output even though the sum still fit in 64 bits.
- `M-carry`: all 64 bits of `a` were set, with `b = 0` and `cin = 1`. All bits of `sum` were zero and `cout = 0`. This time the sum overflowed but the carry output stayed low.

In `examples/Adder/Adder.v`, `[WIDTH-2:0]` gives `sum` only 63 bits when `WIDTH = 64`. The concatenation `{cout, sum}` assigns bit 63 to `cout` and loses the actual carry at bit 64. For your own run, take the exact node IDs from `cases.json` and check each recording's signal paths and time range.

## Optional: reproduce the report to check your simulator {#reproduce-report}

The repository's `examples.ToffeeUT.run` regression script compiles the circuit and runs prewritten tests without calling a model. Passing it confirms your build and simulation toolchain works for this example; model connectivity and workflow checks are separate.

[Install the checkout](00_installation.md#path-b-source-installation) and [set up simulation tools](00_installation.md#4-rtl-builds-and-simulation). Run this from the repository root. `adder-lab` must not exist yet. Use a fresh name throughout for another run.

```bash
status=0
python -m examples.ToffeeUT.run Adder --workspace adder-lab > adder-lab.json || status=$?
test "$status" -eq 1 && cat adder-lab.json
```

**Expect exit code 1** since this RTL intentionally drops one bit. Check the final JSON for `ok: true`, `full_selection: true`, and `tests` showing `PASS: 2` and `FAIL: 2` (`ok` reflects whether the runner itself succeeded, while `tests` reports test outcomes). If it exits 1 without those four results, [diagnose the first build or runtime error](../02_usage/14_troubleshooting.md).

Run this in the same terminal. The returned `project_dir` and `run` identify the full report and four exact nodes even after a single-node replay.

```bash
python - <<'PY'
import json
from pathlib import Path

result = json.loads(Path('adder-lab.json').read_text())
assert result['ok'] is True and result['full_selection'] is True
assert result['tests'] == {'PASS': 2, 'FAIL': 2}
run = Path(result['project_dir']) / result['run']
assert (run / 'coverage.html').is_file()
cases = json.loads((run / 'cases.json').read_text())['cases']
assert len(cases) == 4
assert {node for node, case in cases.items() if case['status'] == 'FAIL'} == {
    'tests/test_adder.py::test_addition[9223372036854775808-0-0]',
    'tests/test_adder.py::test_addition[18446744073709551615-0-1]',
}
print(run, (run / 'coverage.html').resolve().as_uri())
for node, case in cases.items():
    print(case['status'], node)
PY
```

Open the printed `file:` URL in a browser and check the two failures as described above. For the scope of a full verification task and its published issue records, see [results and deliverables](06_summary.md).

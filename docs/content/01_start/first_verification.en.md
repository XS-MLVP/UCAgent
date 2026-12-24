
# Verify Adder with Global

Follow a UCAgent task from request to result. Submit a request in **Global**, find the stage currently running and open the report to check the results. You supply the two files below. The AI agent writes and runs the tests.

This exercise uses **ToffeeUT**, the built-in unit verification application, with a model connected through OpenCode. Give it a circuit (Adder) with a deliberate error and an independent specification to see whether it can find the problem.

Complete [installation and preflight](00_installation.md). Check that OpenCode can chat, `toffee-ut` is available, and Picker and Verilator are ready. With your virtual environment active, create an empty practice directory in your terminal. If it exists, choose a fresh name:

```bash
mkdir ~/ucagent-adder
cd ~/ucagent-adder
```

## 1. Create two input files {#adder-input}

Copy each of the next two command blocks into your terminal in full. `Adder/Adder.v` describes the circuit. Inputs `a` and `b` are the numbers to add, and `cin` is carry-in. Outputs `sum` and `cout` are the sum and carry-out. Leave `sum` one bit short to see what the tests find.

```bash
mkdir Adder
cat > Adder/Adder.v <<'RTL'
module Adder #(parameter WIDTH = 64) (
    input  [WIDTH-1:0] a, b,
    input              cin,
    output [WIDTH-2:0] sum,
    output             cout
);
    assign {cout, sum} = a + b + cin;
endmodule
RTL
```

Write the expected behavior separately in `Adder/README.md`:

```bash
cat > Adder/README.md <<'SPEC'
Verify a 64-bit unsigned combinational Adder. No clock or reset. Sample after settling.
Inputs a and b are 64 bits each; cin is one bit. Compute a + b + cin without losing bits.
sum must hold the low 64 bits and cout the carry in bit 64.
Test zero, ordinary addition, carry-in, bit 63 alone, maximum plus one and random inputs.
SPEC
ls Adder
```

Check that both `Adder.v` and `README.md` appear. Stay in the directory containing `Adder/`.

## 2. Start Global and submit the task

```bash
ucagent global --backend opencode --tui --log
```

`Global · Idle` and an empty agent tree mean Global is waiting for your request. Enter `/help` for a list of commands. Type the following in the bottom input and press **Enter**:

> Use ToffeeUT to verify Adder. Check the high bit and carry-out.

![Global with the Agents tree on the right and the Adder request in the bottom input before submission](global-adder-en.png)

If asked, specify `Adder/` under the launch directory, top module `Adder` and requirements file `Adder/README.md`. Global copies the inputs into a separate task directory under `workspace/`. The originals remain in `Adder/`.

## 3. Find the active stage

Select the Super responsible for Adder in the **Agents** tree. You can also enter `/agents` to list tasks, then `/open task-1` to open one. Replace `task-1` with your task ID, the part before the first `@`.

In the screenshot, **Mission** at the top left shows `Super · task-1@Adder@toffee-ut@ut`. The corresponding directory is `workspace/task-1@Adder@toffee-ut@ut/`. The first stage inventories the inputs and defines the verification scope. **Message** on the right shows the instructions, and **Console** below displays the logs.

![Adder Super page with the full directory name and current stage in Mission, Message on the right, and Console below](global-super-adder.png)

Press **Esc** to return to Global and **wait for the task result notification** (`Idle` only means Global itself is free for your next message). If you run into trouble:

- Empty task tree: ask Global, “Check whether you can find Adder and the main ToffeeUT workflow without starting another task.” If the model does not reply, see [troubleshooting](../02_usage/14_troubleshooting.md).
- Waiting for human input: open the Super and respond to the prompt or review request. Keep the project directory and ID to [pause or resume later](../02_usage/00_lifecycle.md).

## 4. Trace one case through the report {#read-delivery}

First ask in the **Global conversation**, substituting your task ID for `task-1`:

> Check task-1 and list task_id, client_id, task_outcome and evidence_status. If delivered, use ReadAgentArtifact to read the accepted report. Give me the simulation run ID, exact high-bit test name, inputs, expected and actual values, and report path. Otherwise, tell me which step is pending.

Check for both `task_outcome=succeeded` and `evidence_status=accepted` before reading the delivery report. If the task is running or awaiting review, go back to step 3. If execution ended without acceptance, [check the diagnostics](../02_usage/14_troubleshooting.md). **The workflow can be accepted even when the circuit is faulty.**

**Read the report first.** In the accepted `ut_project/docs/Report.md` returned by Global, follow the run link near the top and review the individual test results near the end. `task_id` identifies the task, `client_id` distinguishes executions of that task and `run` identifies the simulation used for delivery.

**Optional: verify the original files in a terminal.** Leave Global open and use a second terminal. Replace `task-1` and `CLIENT_ID` with the `task_id` and `client_id` from Global. Adjust `cd` if your practice directory differs. The script reads the default project's accepted snapshot, checks the receipt, file digests and simulation run, and lists tests that did not pass:

```bash
cd ~/ucagent-adder || exit 1
python3 - task-1 CLIENT_ID <<'PY'
import hashlib, json, sys
from pathlib import Path

task, client = sys.argv[1:]
root = Path('workspace/.ucagent/master_db/task_history') / task / client / 'accepted'
accepted = json.loads((root / 'receipt.json').read_text())
if (accepted['task_id'], accepted['client_id'], accepted['status']) != (task, client, 'succeeded'):
    sys.exit('Wrong execution or status')
digests = {a['path']: a['sha256'] for a in accepted['artifacts']}

def verified(path):
    key = path.relative_to(root).as_posix()
    if hashlib.sha256(path.read_bytes()).hexdigest() != digests.get(key):
        sys.exit(f'Not in receipt or changed: {key}')
    return path

project = root / 'ut_project'
summary = json.loads(verified(project / 'docs/delivery-summary.json').read_text())
run = project / summary['run']
receipt = json.loads(verified(run / 'receipt.json').read_text())
if receipt['run'] != summary['run'] or not receipt['full_selection']:
    sys.exit('Expected a matching full run')
print('Run:', receipt['run'], 'Full selection:', receipt['full_selection'])
print('Delivery:', summary['status'], 'Tests:', summary['tests'])
print('Report:', verified(project / 'docs/Report.md').resolve())
if (run / 'coverage.html').is_file():
    print(verified(run / 'coverage.html').resolve().as_uri())
for node, case in json.loads(verified(run / 'cases.json').read_text())['cases'].items():
    if case['status'] != 'PASS':
        print(case['status'], node)
PY
```

Open the **Report** path in an editor, check the run ID near the top and find the matching test in the per-case details near the end. If the script prints a `file:` URL, open it in a browser, select the failure under **Test results** and inspect **Checks**. If a file is missing, check the launch directory, task ID and delivery status before proceeding. Keep evidence from different runs separate.

Find a vector with only the high bit set: `a = 2^63 = 9223372036854775808`, `b = cin = 0`. The expected `(sum, cout)` is `(9223372036854775808, 0)`. If you see `(0, 1)`, count the bits in `sum`: `[WIDTH-2:0]` has only 63 bits, so the high bit lands in `cout`.

If the test is missing, ask Global to cover this boundary. This may create a new task or execution. Ask for both IDs again, wait for acceptance and repeat this check with the new `run`.

**You are done** when you can identify the run, exact test ID, expected and observed values, and what remains untested. The RTL has a deliberate defect. The number of tests depends on the verification plan.

Enter `/quit` to leave the view. Global and its tasks continue running. Use `/shutdown` on the local Global home screen to close the controller. Next, [review delivery scope](06_summary.md) or [try your own DUT](02_normal_mode.md).

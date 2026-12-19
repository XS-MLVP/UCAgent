# Installation and Environment Issues

## Missing UCAgent or Python

**Symptom**: `make` reports that `ucagent.py` is missing, Python is not executable, or importing `examples.workflow_builder` fails.

**Impact**: Workflows cannot start; this blocks execution upfront.

**Verification**: Run these commands from `examples/workflow_builder/` in the source checkout:

```bash
make configure-check
make configure-show
```

**Resolution**: If you only installed the PyPI package, follow [Install from source](../../../01_start/00_installation.md#path-b-source-installation) to clone the repository and set up Python 3.11+. The parent Makefile invokes `$(PYTHON) $(UCAGENT_HOME)/ucagent.py` and imports examples from that checkout. Run `make configure` to set `UCAGENT_HOME`, `UCAGENT_VENV`, `PYTHON`, and `WS`. If you moved the checkout, check that saved `UCAGENT_VENV` and `PYTHON` values do not still point to the old directory.

**Prevention**: Run `make configure-check` after moving to a new machine to verify paths and local settings. If imports still fail, run `ucagent.py --help` from the source root with the reported `PYTHON` to confirm dependencies are installed in that environment.

## Relationship between `ucagent_env` and setup.py

The parent workflow does not require shell functions named `ucagent_env` or `proxy_on`. Its `setup.py` writes only `.workflow_builder/local.mk`—it does not install packages, touch `~/.bashrc`, or modify your parent shell. Generated workflow targets source their own `ucagent_setup.sh` for those two functions.

Running `make configure` inside a generated workflow invokes a different `setup.py` that reads `config/environment.schema.yaml` and updates local values plus marked blocks in its Makefile and `ucagent_setup.sh`. Check `pwd` before running so you configure the intended root.

## Connection Failures After Proxy Enablement

**Possible causes**: Wrong proxy address or credentials, a tmux session inheriting a different environment, model-endpoint disconnects, timeouts, or proxy instability.

**Verification**: Inspect uppercase and lowercase HTTP/HTTPS proxy variables, `ALL_PROXY`, and `NO_PROXY` in the actual launch context (including the tmux pane). With `WORKFLOW_BUILDER_PROXY_ENABLED=1`, Make exports HTTP/HTTPS proxy variables and unexports `ALL_PROXY`/`all_proxy`; when disabled, it unexports the HTTP/HTTPS proxy variables too. Compare a short request in that environment against a direct connection, and strip credentials before sharing logs.

Generated workflows use their own `WORKFLOW_BUILD_PROXY_ENABLED`. Their `proxy_on` always unsets `ALL_PROXY` and `all_proxy`, while disabling leaves inherited HTTP/HTTPS variables intact.

Keep authenticated URLs out of local configs and screenshots. When using an authenticated proxy, check that runtime credentials reach the child process—`local.mk` can override variables exported in the parent shell.

## Invalid Ports or Missing System Tools

The parent `setup.py` accepts `MCP_SERVER_PORT` and `EVAL_UI_PORT` values from 1 to 65535. UCAgent's `--mcp-server-port -1` picks a free port automatically, with an MCP switch controlling whether the server starts. Verify session and supervisor dependencies with `tmux -V`. Install LibreOffice, Verilator, or similar tools only when required by the generated workflow's `requirements.txt` and environment docs.

## Mixing Virtual Environment and System Python

**Symptom**: Root `make regression` succeeds, while running `python3` directly fails on `typing.NotRequired`, langgraph, or missing packages.

**Verification**: Compare `command -v python3` with the `PYTHON` shown by `make configure-show`, along with their versions and `sys.path`. `configure-show` only prints settings without exporting them to your shell; root `make regression` passes its configured `PYTHON`, whereas invoking the regression Makefile directly defaults to `python3`.

**Resolution**: From the Builder root, run `make -C regression PYTHON=/path/to/venv/bin/python checker_descriptions`, substituting your actual `PYTHON` path. Interpreter mismatches do not call for Checker changes.

## Local Configuration Not Taking Effect

Inspect saved settings with `make configure-show`, then run `make -n WS=/path/to/workspace run` to see which paths Make expands. Command-line flags override local configuration, and assignments in `.workflow_builder/local.mk` override matching environment variables. Fix broken local settings with `make configure` or `python3 setup.py --non-interactive --set KEY=VALUE`.

## Proxy Credentials and Business Dependencies

The Builder ignores proxy URLs containing userinfo when picking environment defaults, and `make configure` rejects URLs with embedded credentials even when proxy support is disabled. If runtime needs an authenticated proxy, pass `make LOCAL_CONFIG=/dev/null` with explicit settings as described in [the launch instructions](../02_usage/03_build_workflow.md#environment-startup-methods). Verify the tmux process receives the needed settings, strip tokens and authenticated URLs before sharing logs, and check both versions and actual capabilities of business dependencies.
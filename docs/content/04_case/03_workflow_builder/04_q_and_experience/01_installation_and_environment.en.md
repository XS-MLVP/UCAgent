
# Installation and Environment Issues

## Missing UCAgent or Python

**Symptom**: `make` reports that `ucagent.py` is missing, Python is not executable, or importing `examples.workflow_builder` fails.

**Impact**: Workflows cannot start; this is a blocking issue that must be resolved before execution.

**Verification**: Run these commands from the source checkout's `examples/workflow_builder/` directory:

```bash
make configure-check
make configure-show
```

**Resolution**: If you only installed the PyPI package, follow [Install from source](../../../01_start/00_installation.md#path-b-source-installation) to get the checkout and Python 3.11+ environment. The parent Makefile invokes `$(PYTHON) $(UCAGENT_HOME)/ucagent.py` and imports the examples from that checkout. Run `make configure` and set `UCAGENT_HOME`, `UCAGENT_VENV`, `PYTHON`, and `WS`. After moving the source path, verify the saved `UCAGENT_VENV` and `PYTHON` do not still point to the old environment.

**Prevention**: After migrating machines, run `make configure-check`. It verifies paths and local settings. For persistent import errors, use the reported `PYTHON` to run `ucagent.py --help` from the source root and verify dependencies were installed in that environment.

## Relationship between `ucagent_env` and setup.py

The parent workflow does not require shell functions named `ucagent_env` or `proxy_on`. Its `setup.py` only saves `.workflow_builder/local.mk`; it does not install dependencies, edit `~/.bashrc`, or change the parent shell. Generated workflow run targets source their own `ucagent_setup.sh` for these two functions.

`make configure` in the generated workflow calls a different `setup.py`. It reads `config/environment.schema.yaml` and updates local values and marked blocks in the Makefile and `ucagent_setup.sh`. Use `pwd` to confirm which directory you are configuring.

## Connection Failures After Proxy Enablement

**Possible causes**: Incorrect proxy address or credentials, a tmux session using a different environment, model service disconnections, timeouts, or proxy instability.

**Verification**: Check the uppercase and lowercase HTTP/HTTPS proxy variables, `ALL_PROXY`, and `NO_PROXY` in the actual launch environment, including the tmux pane. When local config is loaded with `WORKFLOW_BUILDER_PROXY_ENABLED=1`, Make exports the HTTP/HTTPS variables and unexports `ALL_PROXY` and `all_proxy`; when disabled, it unexports HTTP/HTTPS proxy variables as well. Compare a short request in the same environment with a direct connection. Redact credentials before sharing diagnostics.

The generated workflow uses its own `WORKFLOW_BUILD_PROXY_ENABLED`. Its `proxy_on` always unsets `ALL_PROXY` and `all_proxy`; when disabled, it leaves inherited HTTP/HTTPS variables in place.

Keep authenticated URLs out of local configuration and screenshots. If authentication is required, verify that runtime credentials reach the actual process: `local.mk` can override variables exported by the parent shell.

## Invalid Ports or Missing System Tools

The parent's `setup.py` accepts `MCP_SERVER_PORT` and `EVAL_UI_PORT` values from 1 to 65535. UCAgent's `--mcp-server-port -1` selects an available port automatically; an MCP service flag controls whether it starts. Use `tmux -V` to verify the session and child supervision dependency. Install LibreOffice, Verilator, or similar commands only when required by the generated workflow's `requirements.txt` and environment documentation.

## Mixing Virtual Environment and System Python

**Symptom**: A regression can run via the root `make regression`, but direct `python3` fails due to `typing.NotRequired`, langgraph, or missing packages.

**Verification**: Compare `command -v python3` and the `PYTHON` reported by `make configure-show`, including their versions and `sys.path`. `configure-show` displays settings without exporting them to your shell. The root regression passes its effective `PYTHON`; the regression Makefile defaults to `python3` when invoked directly.

**Resolution**: From the Builder root, run `make -C regression PYTHON=/path/to/venv/bin/python checker_descriptions`, replacing the example path with the actual `PYTHON`. An interpreter error does not require a Checker change.

## Local Configuration Not Taking Effect

Use `make configure-show` to inspect saved values and `make -n WS=/path/to/workspace run` to see the paths Make will use. Command-line assignments override local configuration, whose assignments in `.workflow_builder/local.mk` override corresponding environment variables. Fix invalid local settings with `make configure` or `python3 setup.py --non-interactive --set KEY=VALUE`.

## Proxy Credentials and Business Dependencies

The Builder skips proxy URLs with user information when reading environment defaults. Even with proxy support disabled, `make configure` rejects URLs containing credentials. For an authenticated proxy at runtime, use `make LOCAL_CONFIG=/dev/null` with explicit paths as shown in [the launch instructions](../02_usage/03_build_workflow.md#environment-startup-methods). Verify the actual tmux process receives the required runtime settings. Remove tokens and authenticated URLs from shared logs. Check the version and capabilities of business dependencies in addition to their presence.

# Run serial verification while retaining each task's original workspace.
PYTHON ?= python3
REPO_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)
BATCH_OUTPUT ?= $(REPO_ROOT)/examples/BatchRun/output
DUTS ?= Adder Mux FSM
SIM ?= verilator
CFG ?=

.PHONY: api_batch mcp_batch
api_batch: backend_args := --backend langchain --loop
mcp_batch: backend_args := --backend blank --mcp-server --mcp-server-host 127.0.0.1 --mcp-server-port -1
api_batch mcp_batch:
	@mkdir -p "$(BATCH_OUTPUT)"
	@set -eu; \
		output=$$(cd "$(BATCH_OUTPUT)" && pwd -P); \
		batch=$$(mktemp -d "$$output/$@.XXXXXX"); \
		printf 'Batch workspace: %s\n' "$$batch"; \
		for dut in $(DUTS); do \
			workspace="$$batch/$$dut"; \
			printf 'Preparing %s in %s\n' "$$dut" "$$workspace"; \
			$(PYTHON) "$(REPO_ROOT)/ucagent.py" prepare-workspace \
				--app "$(REPO_ROOT)/ucagent/applications/UnitTest" --workflow unittest \
				--source "$(REPO_ROOT)/examples/$$dut" --workspace "$$workspace" --dut "$$dut" \
				--options '{"simulator":"$(SIM)"}'; \
			$(PYTHON) "$(REPO_ROOT)/ucagent.py" "$$workspace" "$$dut" \
				--agent-mode single --workflow unittest:unittest --no-embed-tools --exit-on-completion \
				--log-file "$$workspace/ucagent.log" --msg-file "$$workspace/messages.log" \
				$(backend_args) $(if $(strip $(CFG)),--config "$(CFG)") $(ARGS) \
				--override vmanager.progress_file=ucagent_info.json; \
			$(PYTHON) "$(REPO_ROOT)/examples/BatchRun/check_completion.py" "$$workspace"; \
		done

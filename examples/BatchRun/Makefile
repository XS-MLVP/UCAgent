# Run serial verification while retaining each task's original workspace.
SHELL := /bin/bash
PYTHON ?= python3
REPO_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)
BATCH_OUTPUT ?= $(REPO_ROOT)/examples/BatchRun/output
DUTS ?= Adder Mux FSM
APPLICATION ?= toffee-ut:ut
PREPARE_OPTIONS ?= {}
CFG ?=

.PHONY: api_batch mcp_batch
api_batch: backend_args := --backend langchain --loop
mcp_batch: backend_args := --backend blank --mcp-server --mcp-server-host 127.0.0.1 --mcp-server-port -1 --human
api_batch mcp_batch:
	@mkdir -p "$(BATCH_OUTPUT)"
	@set -euo pipefail; \
		output=$$(cd "$(BATCH_OUTPUT)" && pwd -P); \
		batch=$$(mktemp -d "$$output/$@.XXXXXX"); \
		printf 'Batch workspace: %s\n' "$$batch"; \
		for dut in $(DUTS); do \
			printf 'Preparing %s under %s\n' "$$dut" "$$batch"; \
			workspace=$$($(PYTHON) "$(REPO_ROOT)/ucagent.py" "$$batch" "$$dut" --prepare-only \
				--application "$(APPLICATION)" \
				--source "$(REPO_ROOT)/examples/$$dut" \
				--prepare-options '$(PREPARE_OPTIONS)' $(if $(strip $(CFG)),--config "$(CFG)") | tail -n 1); \
			$(PYTHON) "$(REPO_ROOT)/ucagent.py" "$$workspace" "$$dut" \
				--agent-mode single --application "$(APPLICATION)" --no-embed-tools --exit-on-completion \
				--log-file "$$workspace/ucagent.log" --msg-file "$$workspace/messages.log" \
				$(backend_args) $(if $(strip $(CFG)),--config "$(CFG)") $(ARGS) \
				--override vmanager.progress_file=ucagent_info.json; \
			$(PYTHON) "$(REPO_ROOT)/examples/BatchRun/check_completion.py" "$$workspace"; \
		done

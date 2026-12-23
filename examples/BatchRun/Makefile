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
mcp_batch: backend_args := --no-loop --override runtime_options.agent_model_enabled=False --mcp-server --mcp-server-host 127.0.0.1 --mcp-server-port -1 --human
api_batch mcp_batch:
	@mkdir -p "$(BATCH_OUTPUT)"
	@set -euo pipefail; \
		output=$$(cd "$(BATCH_OUTPUT)" && pwd -P); \
		batch=$$(mktemp -d "$$output/$@.XXXXXX"); \
		printf 'Batch workspace: %s\n' "$$batch"; \
		for dut in $(DUTS); do \
			$(PYTHON) "$(REPO_ROOT)/ucagent.py" "$$batch" "$$dut" \
				--source "$(REPO_ROOT)/examples/$$dut" --application "$(APPLICATION)" \
				--prepare-options '$(subst ','"'"',$(PREPARE_OPTIONS))' --agent-mode single \
				--no-embed-tools --exit-on-completion --log \
				$(backend_args) $(if $(strip $(CFG)),--config "$(CFG)") $(ARGS); \
		done

# Unified Global / Super / Sub launcher.
# Also usable directly: make -f make/multi.mk multi_help

## Multi Agent
ROOT_DIR := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/..)
PYTHON ?= python3
MULTI_PYTHON ?= $(if $(wildcard $(ROOT_DIR)/.venv/bin/python),$(ROOT_DIR)/.venv/bin/python,$(PYTHON))
MULTI_UCAGENT ?= $(MULTI_PYTHON) "$(ROOT_DIR)/ucagent.py"
WORKSPACE ?= $(CURDIR)/workspace
MULTI_CONFIG ?= $(ROOT_DIR)/config.yaml
MULTI_UI ?= --tui

# Other MULTI_* variables are optional; see multi_help for their purpose.
WORKSPACE_ABS = $(abspath $(WORKSPACE))
MULTI_LAUNCH = $(MULTI_UCAGENT) "$(WORKSPACE_ABS)/" $(if $(MULTI_DUT),"$(MULTI_DUT)") \
	--agent-mode multi --log --config "$(MULTI_CONFIG)" \
	$(if $(MULTI_APPLICATION),--override 'multi.global.policy.application_selectors=["$(MULTI_APPLICATION)"]') \
	$(if $(MULTI_WORKFLOW),--override 'multi.global.policy.allowed_workflows=["$(MULTI_WORKFLOW)"]') \
	$(if $(MULTI_TASK_NAME),--task-name "$(MULTI_TASK_NAME)") \
	$(if $(MULTI_TASK_WORKFLOW),--application $(MULTI_TASK_WORKFLOW)) \
	$(if $(MULTI_BACKEND),--backend $(MULTI_BACKEND)) \
	$(if $(MULTI_MAX_PARALLEL_SUBS),--max-subs $(MULTI_MAX_PARALLEL_SUBS)) \
	$(if $(MULTI_MAX_PARALLEL),--override 'multi.global.policy.max_parallel_supers=$(MULTI_MAX_PARALLEL)') \
	$(if $(MULTI_MAX_RUNS),--override 'multi.global.policy.max_runs_per_request=$(MULTI_MAX_RUNS)') \
	$(MULTI_OVERRIDES) $(MULTI_MCP_SERVER) \
	$(if $(strip $(MULTI_PROMPT)),--loop-msg "$(MULTI_PROMPT)") \
	$(MULTI_UI) $(MULTI_ARGS)

.PHONY: multi multi_tui multi_interactive multi_check multi_help
multi: ## Launch Global; optionally select an initial DUT/workflow
	@test -f "$(MULTI_CONFIG)" || { echo "Error: config not found: $(MULTI_CONFIG)"; echo "Set MULTI_CONFIG=/path/to/config.yaml"; exit 1; }
	@mkdir -p "$(WORKSPACE_ABS)"
	$(MULTI_LAUNCH)

multi_tui: MULTI_UI := --tui
multi_tui: multi ## Launch Global with the TUI (default)
multi_interactive: MULTI_UI := --human
multi_interactive: multi ## Launch Global with the interactive console

multi_check: ## Check the config path and show launch inputs without starting a model
	@test -f "$(MULTI_CONFIG)" || { echo "Error: config not found: $(MULTI_CONFIG)"; exit 1; }
	@printf '%s\n' "workspace: $(WORKSPACE_ABS)" "config: $(MULTI_CONFIG)" \
		"application source: $(MULTI_APPLICATION)" "catalog restriction: $(MULTI_WORKFLOW)" "initial workflow: $(MULTI_TASK_WORKFLOW)"

multi_help: ## Show unified Multi launch options
	@printf '%s\n' \
		'Usage: make multi [VARIABLE=value ...]' \
		'' \
		'  WORKSPACE            management root (default: ./workspace)' \
		'  MULTI_CONFIG         config file (default: repository config.yaml)' \
		'  MULTI_BACKEND        Global backend; inherited unless a child overrides it' \
		'  MULTI_TASK_NAME      optional Super directory suffix, e.g. Adder-UT' \
		'  MULTI_DUT            optional initial DUT name' \
		'  MULTI_TASK_WORKFLOW  initial workflow selector, e.g. toffee-ut:ut' \
		'  MULTI_PROMPT         initial request or supplemental task instructions' \
		'  MULTI_APPLICATION    optional application source path or ID' \
		'  MULTI_WORKFLOW       restrict the catalog to one workflow' \
		'  MULTI_MAX_PARALLEL_SUBS / MULTI_MAX_PARALLEL / MULTI_MAX_RUNS  execution limits' \
		'  MULTI_UI             --tui (default), --human, or empty for headless' \
		'  MULTI_OVERRIDES      additional --override arguments' \
		'  MULTI_ARGS           additional UCAgent flags' \
		'  MULTI_MCP_SERVER     optional MCP flags; CLI backends enable MCP automatically' \
		'' \
		'Examples (use the same target for every workflow):' \
		'  make multi MULTI_BACKEND=opencode' \
		'  make multi MULTI_TASK_NAME=Adder-UT MULTI_DUT=Adder MULTI_TASK_WORKFLOW=toffee-ut:ut' \
		'' \
		'Use multi_check to inspect inputs, or make -n multi to preview the command.'

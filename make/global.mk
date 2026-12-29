# Global orchestration with Single or Multi workflows.
# Also usable directly: make -f make/global.mk global_help

## Global orchestration
ROOT_DIR := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/..)
ifeq ($(words $(MAKEFILE_LIST)),1)
include $(ROOT_DIR)/make/parameters.mk
endif
PYTHON ?= python3
GLOBAL_PYTHON ?= $(if $(wildcard $(ROOT_DIR)/.venv/bin/python),$(ROOT_DIR)/.venv/bin/python,$(PYTHON))
GLOBAL_UCAGENT ?= $(GLOBAL_PYTHON) "$(ROOT_DIR)/ucagent.py"
WORKSPACE ?= $(CURDIR)/workspace
GLOBAL_CONFIG ?=
GLOBAL_UI ?= --ui tui

# Other GLOBAL_* variables are optional; see global_help for their purpose.
# GNU Make's abspath splits directory names at spaces. Let the CLI normalize the full path.
WORKSPACE_ABS = $(if $(filter /%,$(firstword $(WORKSPACE))),,$(CURDIR)/)$(WORKSPACE)
GLOBAL_AGENT_MODE ?= multi
GLOBAL_SOURCE ?= $(GLOBAL_DUT)
ifneq ($(filter global global_tui global_interactive global_check,$(MAKECMDGOALS)),)
ifneq ($(GLOBAL_AGENT_MODE),single)
ifneq ($(GLOBAL_AGENT_MODE),multi)
$(error GLOBAL_AGENT_MODE must be single or multi)
endif
endif
ifneq ($(strip $(GLOBAL_SOURCE)),)
ifeq ($(strip $(GLOBAL_DUT)),)
$(error Set GLOBAL_DUT to the module name when specifying GLOBAL_SOURCE)
endif
else ifneq ($(strip $(GLOBAL_DUT)),)
$(error GLOBAL_SOURCE must name a nonempty source directory)
endif
endif
GLOBAL_LAUNCH = $(GLOBAL_UCAGENT) global --root "$(WORKSPACE_ABS)" $(if $(strip $(GLOBAL_DUT)),--start "$(GLOBAL_SOURCE)" --dut "$(GLOBAL_DUT)" --$(GLOBAL_AGENT_MODE)) \
	--log $(if $(GLOBAL_CONFIG),--config "$(GLOBAL_CONFIG)") \
	$(if $(GLOBAL_APPLICATION),--override 'management.catalog.application_selectors=["$(GLOBAL_APPLICATION)"]') \
	$(if $(GLOBAL_WORKFLOW),--override 'global.policy.allowed_workflows=["$(GLOBAL_WORKFLOW)"]') \
	$(if $(GLOBAL_TASK_NAME),--name "$(GLOBAL_TASK_NAME)") \
	$(if $(GLOBAL_TASK_WORKFLOW),--app "$(GLOBAL_TASK_WORKFLOW)") \
	$(if $(GLOBAL_BACKEND),--backend $(GLOBAL_BACKEND)) \
	$(if $(and $(GLOBAL_DUT),$(MAX_PARALLEL_SUBS)),--max-subs $(MAX_PARALLEL_SUBS)) \
	$(if $(GLOBAL_MAX_PARALLEL),--override 'global.policy.max_parallel_supers=$(GLOBAL_MAX_PARALLEL)') \
	$(if $(GLOBAL_MAX_RUNS),--override 'global.policy.max_runs_per_request=$(GLOBAL_MAX_RUNS)') \
	$(GLOBAL_OVERRIDES) $(GLOBAL_MCP_SERVER) \
	$(if $(strip $(GLOBAL_PROMPT)),--message "$(GLOBAL_PROMPT)") \
	$(GLOBAL_UI) $(GLOBAL_ARGS)

.PHONY: global global_tui global_interactive global_check global_help
global: ## Launch Global; optionally select an initial DUT/workflow
	@test -z "$(GLOBAL_CONFIG)" || test -f "$(GLOBAL_CONFIG)" || { echo "Error: config not found: $(GLOBAL_CONFIG)"; echo "Set GLOBAL_CONFIG=/path/to/config.yaml"; exit 1; }
	$(GLOBAL_LAUNCH)

global_tui: GLOBAL_UI := --ui tui
global_tui: global ## Launch Global with the TUI (default)
global_interactive: GLOBAL_UI := --ui console
global_interactive: global ## Launch Global with the interactive console

global_check: ## Check the config path and show launch inputs without starting a model
	@test -z "$(GLOBAL_CONFIG)" || test -f "$(GLOBAL_CONFIG)" || { echo "Error: config not found: $(GLOBAL_CONFIG)"; exit 1; }
	@printf '%s\n' "workspace: $(WORKSPACE_ABS)" "config: $(GLOBAL_CONFIG)" \
		"DUT: $(GLOBAL_DUT)" "input directory: $(GLOBAL_SOURCE)" \
		"application source: $(GLOBAL_APPLICATION)" "catalog restriction: $(GLOBAL_WORKFLOW)" "initial workflow: $(GLOBAL_TASK_WORKFLOW)"

global_help: ## Show Global launch options
	@printf '%s\n' \
		'Usage: make global [VARIABLE=value ...]' \
		'' \
		'  WORKSPACE            management root (default: ./workspace)' \
		'  GLOBAL_CONFIG         config file (default: caller config.yaml)' \
		'  GLOBAL_BACKEND        Global backend only; configure task backends separately' \
		'  GLOBAL_TASK_NAME      optional task directory suffix, e.g. Adder-UT' \
		'  GLOBAL_AGENT_MODE      single or multi (default) for the initial task' \
		'  GLOBAL_DUT            optional initial DUT name' \
		'  GLOBAL_SOURCE         initial input directory (default: ./<DUT name>)' \
		'  GLOBAL_TASK_WORKFLOW  initial workflow selector, e.g. toffee-ut:ut' \
		'  GLOBAL_PROMPT         initial request or supplemental task instructions' \
		'  GLOBAL_APPLICATION    optional application source path or ID' \
		'  GLOBAL_WORKFLOW       restrict the catalog to one workflow' \
		'  MAX_PARALLEL_SUBS / GLOBAL_MAX_PARALLEL / GLOBAL_MAX_RUNS  execution limits' \
		'  GLOBAL_UI             --ui tui (default), --ui console, or --ui none for headless (empty inherits settings)' \
		'  GLOBAL_OVERRIDES      additional --override arguments' \
		'  GLOBAL_ARGS           additional UCAgent flags' \
		'  GLOBAL_MCP_SERVER     optional MCP flags; CLI backends enable MCP automatically' \
		'' \
		'Examples (use the same target for every workflow):' \
		'  make global GLOBAL_BACKEND=opencode' \
		'  make global GLOBAL_TASK_NAME=Adder-UT GLOBAL_DUT=Adder GLOBAL_SOURCE=examples/Adder GLOBAL_TASK_WORKFLOW=toffee-ut:ut' \
		'' \
		'Use global_check to inspect inputs, or make -n global to preview the command.'

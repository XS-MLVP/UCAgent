# Compare two RTL revisions in independent ToffeeUT workspaces.
PYTHON ?= python3
REPO_ROOT := $(abspath ../..)
UCAGENT = $(PYTHON) "$(REPO_ROOT)/ucagent.py"
PROJECT_ROOT ?= ../../workspace/increment-test
BASELINE_NAME ?= baseline
CHANGED_NAME ?= changed
export PROJECT_ROOT BASELINE_NAME CHANGED_NAME
CONFIG := $(CURDIR)/toffee_ut.yaml
BACKEND ?= opencode
CHECK = PYTHONPATH="$(REPO_ROOT):$${PYTHONPATH:-}" $(PYTHON) workspace.py
VERIFY = Adder --application toffee-ut:ut --config "$(CONFIG)" --backend "$(BACKEND)" --tui --mcp-server --mcp-server-port -1 --loop $(ARGS)

.PHONY: baseline resume_baseline prepare verify
.NOTPARALLEL:

baseline resume_baseline:
	@task_workspace="$$($(CHECK) $@)" && $(UCAGENT) "$$task_workspace" $(VERIFY)

prepare:
	@$(CHECK) prepare

verify:
	@task_workspace="$$($(CHECK) verify)" && $(UCAGENT) "$$task_workspace" $(VERIFY)

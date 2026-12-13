# Compare two RTL revisions in independent ToffeeUT workspaces.
PYTHON ?= python3
REPO_ROOT := $(abspath ../..)
UCAGENT = $(PYTHON) "$(REPO_ROOT)/ucagent.py"
BASELINE ?= ../../workspace/Adder_baseline
WORKSPACE ?= ../../workspace/Adder_changed
export BASELINE WORKSPACE
CONFIG := $(CURDIR)/toffee_ut.yaml
BACKEND ?= opencode
CHECK = PYTHONPATH="$(REPO_ROOT):$${PYTHONPATH:-}" $(PYTHON) workspace.py
VERIFY = Adder --application toffee-ut:ut --config "$(CONFIG)" --backend "$(BACKEND)" --tui --mcp-server --mcp-server-port -1 --loop $(ARGS)

.PHONY: baseline resume_baseline prepare verify
.NOTPARALLEL:

baseline resume_baseline:
	$(CHECK) $@
	$(UCAGENT) "$$BASELINE" $(VERIFY)

prepare:
	$(CHECK) prepare

verify:
	$(CHECK) verify
	$(UCAGENT) "$$WORKSPACE" $(VERIFY)

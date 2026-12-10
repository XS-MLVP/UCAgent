# Compare two RTL revisions in independent ToffeeUT workspaces.
PYTHON ?= python3
REPO_ROOT := $(abspath ../..)
UCAGENT = $(PYTHON) "$(REPO_ROOT)/ucagent.py"
BASELINE ?= ../../output/workspace_Adder
WORKSPACE ?= output/workspace_Adder_changed
CONFIG := $(CURDIR)/toffee_ut.yaml
BACKEND ?= opencode

.PHONY: baseline prepare verify

baseline:
	$(MAKE) -C "$(REPO_ROOT)" test_Adder CWD="$(abspath $(BASELINE))" CFG="$(CONFIG)" BACKEND="$(BACKEND)" ARGS="$(ARGS)"

prepare:
	@test ! -e "$(WORKSPACE)" && test ! -L "$(WORKSPACE)" || { echo "Choose a new WORKSPACE, or run make verify to resume." >&2; exit 1; }
	mkdir -p "$(WORKSPACE)/Adder"
	cp Adder_new.v "$(WORKSPACE)/Adder/Adder.v"
	cp Adder_new_README.md "$(WORKSPACE)/Adder/README.md"

verify:
	@test -f "$(WORKSPACE)/Adder/Adder.v" || { echo "Run make prepare first." >&2; exit 1; }
	$(UCAGENT) "$(WORKSPACE)" Adder --application toffee-ut:ut --config "$(CONFIG)" \
		--backend "$(BACKEND)" --tui --mcp-server --mcp-server-port -1 --loop $(ARGS)

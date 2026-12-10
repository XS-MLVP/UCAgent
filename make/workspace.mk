# DUT workspace preparation, verification, and cleanup.

## DUT verification
CWD ?= output/workspace_$*
GUIDE_DOC_CACHE ?= guide_doc
CFG ?= config.yaml
APPLICATION ?= toffee-ut:ut
PREPARE_OPTIONS ?= {}
OUTPUT ?=
MAX_SUBAGENTS ?= 2
SRC ?= examples
LOOP ?= --loop
# Keep stem-dependent values recursive for each DUT target.
WORKSPACE_ARGS = "$(CWD)/" "$(or $(DUT),$*)" --config "$(CFG)" --application "$(APPLICATION)" $(if $(OUTPUT),--output "$(OUTPUT)") $(if $(BACKEND),--backend "$(BACKEND)")
WORKSPACE_CMD = $(CMD) $(WORKSPACE_ARGS) -s -hm --tui --mcp-server

# Workspace assets
refresh_%: ## Remove copied guide_doc and skills; restart UCAgent to refresh
	$(PYTHON) ucagent/scripts/refresh_workspace_assets.py --workspace "$(CWD)" --guide-doc-cache "$(GUIDE_DOC_CACHE)"

init_%: ## Prepare source inputs for the selected workflow (default: ToffeeUT)
	$(PYTHON) -m ucagent prepare-workspace --application "$(APPLICATION)" --source "$(SRC)/$*" --workspace "$(CWD)" --dut "$(or $(DUT),$*)" --options '$(PREPARE_OPTIONS)'

# Verification
# List specialized targets first for Make versions that try patterns in order.
test_multi_%: init_% ## Run Global/Super/Sub with the selected initial workflow
	$(WORKSPACE_CMD) --loop --agent-mode multi --max-subagents $(MAX_SUBAGENTS) --no-embed-tools --log $(ARGS)

test_with_master_%: init_% ## Run verification connected to MASTER_IP
	$(WORKSPACE_CMD) $(LOOP) --master $(MASTER_IP) --export-cmd-api $(ARGS)

test_%: init_% ## Run verification in the TUI (default: ToffeeUT)
	$(WORKSPACE_CMD) $(LOOP) $(ARGS)

continue_%: ## Resume the selected workflow without preparing inputs again
	$(CMD) $(WORKSPACE_ARGS) $(ARGS)

# Workspace cleanup
reset_%: ## Remove generated tests, agent state, reports, and workspace Markdown
	rm $(CWD)/unit_test -rf  || true
	rm $(CWD)/.ucagent -rf  || true
	rm $(CWD)/uc_test_report -rf  || true
	rm $(CWD)/*.md -rf  || true

clean_%: ## Remove the entire DUT workspace
	rm -rf $(CWD)

clean_test_%: ## Remove only the generated unit_test directory
	rm -rf $(CWD)/unit_test

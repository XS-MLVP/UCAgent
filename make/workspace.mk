# DUT workspace preparation, verification, and cleanup.

## DUT verification
CWD ?= $(WORKSPACE)/$*
GUIDE_DOC_CACHE ?= guide_doc
CFG ?= config.yaml
APPLICATION ?= toffee-ut:ut
PREPARE_OPTIONS ?= {}
OUTPUT ?=
MAX_PARALLEL_SUBS ?= 2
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
test_multi_%: override CWD = $(WORKSPACE)
test_multi_%: ## Run Global/Super/Sub with the selected initial workflow
	$(WORKSPACE_CMD) --loop --agent-mode multi --override 'multi.global.policy.workspace_roots=["$(abspath $(SRC)/$*)"]' $(if $(MULTI_TASK_NAME),--task-name "$(MULTI_TASK_NAME)") --prepare-options '$(subst ','"'"',$(PREPARE_OPTIONS))' --max-subs $(MAX_PARALLEL_SUBS) --no-embed-tools --log $(ARGS)

test_with_master_%: init_% ## Run verification connected to MASTER_IP
	$(WORKSPACE_CMD) $(LOOP) --master $(MASTER_IP) --export-cmd-api $(ARGS)

test_%: init_% ## Run verification in the TUI (default: ToffeeUT)
	$(WORKSPACE_CMD) $(LOOP) $(ARGS)

continue_%: ## Resume the selected workflow without preparing inputs again
	$(CMD) $(WORKSPACE_ARGS) $(ARGS)

# Workspace cleanup
reset_%: ## Partial reset is unsupported; use clean_<DUT> then init_<DUT>
	@echo "Partial reset is unsupported: clean_$* deletes the whole workspace; init_$* prepares inputs again."
	@exit 2

# Keep the specific pattern before clean_% so it cannot select another project.
clean_test_%: ## Partial test deletion is unsupported; use clean_<DUT> for a fresh project
	@echo "Partial test deletion is unsupported: use clean_$* for a fresh workspace."
	@exit 2

clean_%: ## Delete the stopped DUT workspace selected by CWD, including inputs and history
	$(PYTHON) -m ucagent.util.workspace_cleanup project --workspace '$(subst ','"'"',$(CWD))'

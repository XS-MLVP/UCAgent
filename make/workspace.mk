# DUT workspace preparation and verification.

## DUT verification
CWD ?= $(WORKSPACE)/$*
GUIDE_DOC_CACHE ?= guide_doc
CFG ?= config.yaml
APPLICATION ?= toffee-ut:ut
PREPARE_OPTIONS ?= {}
OUTPUT ?=
SRC ?= examples
LOOP ?= --loop
# Keep stem-dependent values recursive for each DUT target.
WORKSPACE_ARGS = "$(CWD)/" "$(or $(DUT),$*)" $(if $(filter command line environment override,$(origin CFG)),--config "$(CFG)") $(if $(filter command line environment override,$(origin APPLICATION)),--application "$(APPLICATION)") $(if $(OUTPUT),--output "$(OUTPUT)") $(if $(BACKEND),--backend "$(BACKEND)")
TASK_ARGS = "$(WORKSPACE)" "$(or $(DUT),$*)" --source "$(SRC)/$*" --config "$(CFG)" --application "$(APPLICATION)" $(if $(TASK_NAME),--task-name "$(TASK_NAME)") --prepare-options '$(subst ','"'"',$(PREPARE_OPTIONS))' $(if $(OUTPUT),--output "$(OUTPUT)") $(if $(BACKEND),--backend "$(BACKEND)")
TASK_CMD = $(CMD) $(TASK_ARGS)

# Workspace assets
refresh_%: ## Remove copied guide_doc and skills; restart UCAgent to refresh
	@if [ "$(origin CWD)" != "command line" ] && [ "$(origin CWD)" != "environment" ]; then \
		echo "Set CWD to the full task directory before refreshing copied assets."; exit 2; \
	fi
	$(PYTHON) ucagent/scripts/refresh_workspace_assets.py --workspace "$(CWD)" --guide-doc-cache "$(GUIDE_DOC_CACHE)"

# Verification
# List specialized targets first for Make versions that try patterns in order.
test_multi_%: MAX_PARALLEL_SUBS ?= 2
test_multi_%: ## Run a workflow directly with Super and Subs
	$(TASK_CMD) -s -hm --tui --mcp-server --loop --agent-mode multi --max-subs $(MAX_PARALLEL_SUBS) --no-embed-tools --log $(ARGS)

test_with_master_%: ## Prepare a numbered Single task and connect it to MASTER_IP
	$(TASK_CMD) -s -hm --tui --mcp-server $(LOOP) --master $(MASTER_IP) --export-cmd-api $(ARGS)

test_%: ## Prepare a numbered Single task and run verification in the TUI
	$(TASK_CMD) -s -hm --tui --mcp-server $(LOOP) $(ARGS)

continue_%: ## Resume a numbered task by setting CWD to its task directory
	@if [ "$(origin CWD)" != "command line" ] && [ "$(origin CWD)" != "environment" ]; then \
		echo "Set CWD to the full task directory, for example WORKSPACE/task-1@DUT@$(subst :,@,$(APPLICATION))."; exit 2; \
	fi
	$(CMD) $(WORKSPACE_ARGS) $(ARGS)

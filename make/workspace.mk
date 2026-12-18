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
TASK_ARGS = "$(WORKSPACE)" "$(or $(DUT),$*)" --source "$(SRC)/$*" --config "$(CFG)" --application "$(APPLICATION)" $(if $(TASK_NAME),--task-name "$(TASK_NAME)") --prepare-options '$(subst ','"'"',$(PREPARE_OPTIONS))' $(if $(OUTPUT),--output "$(OUTPUT)") $(if $(BACKEND),--backend "$(BACKEND)")
TASK_CMD = $(CMD) $(TASK_ARGS)

# Workspace assets
refresh_%: ## Remove copied guide_doc and skills; restart UCAgent to refresh
	@if [ "$(origin CWD)" != "command line" ] && [ "$(origin CWD)" != "environment" ]; then \
		echo "Set CWD to the full task directory before refreshing copied assets."; exit 2; \
	fi
	$(PYTHON) ucagent/scripts/refresh_workspace_assets.py --workspace "$(CWD)" --guide-doc-cache "$(GUIDE_DOC_CACHE)"

init_%: ## Allocate a numbered Single task and prepare its source inputs
	$(TASK_CMD) --prepare-only

# Verification
# List specialized targets first for Make versions that try patterns in order.
test_multi_%: override CWD = $(WORKSPACE)
test_multi_%: ## Run Global/Super/Sub with the selected initial workflow
	$(TASK_CMD) -s -hm --tui --mcp-server --loop --agent-mode multi --max-subs $(MAX_PARALLEL_SUBS) --no-embed-tools --log $(ARGS)

test_with_master_%: ## Prepare a numbered Single task and connect it to MASTER_IP
	$(TASK_CMD) -s -hm --tui --mcp-server $(LOOP) --master $(MASTER_IP) --export-cmd-api $(ARGS)

test_%: ## Prepare a numbered Single task and run verification in the TUI
	$(TASK_CMD) -s -hm --tui --mcp-server $(LOOP) $(ARGS)

continue_%: ## Resume a numbered Single task by setting CWD to its task directory
	@if [ "$(origin CWD)" != "command line" ] && [ "$(origin CWD)" != "environment" ]; then \
		echo "Set CWD to the full task directory, for example WORKSPACE/task-1@DUT@$(subst :,@,$(APPLICATION))."; exit 2; \
	fi
	$(CMD) $(WORKSPACE_ARGS) $(ARGS)

# Workspace cleanup
.PHONY: force_workspace_cleanup
force_workspace_cleanup:

clean_%: force_workspace_cleanup ## Delete a stopped WORKSPACE child by name or numbered task ID
	$(PYTHON) -m ucagent.util.workspace_cleanup child --workspace='$(subst ','"'"',$(WORKSPACE))' --name='$(subst ','"'"',$*)'

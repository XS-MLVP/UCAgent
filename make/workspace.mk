# DUT workspace preparation and verification.

## DUT verification
CFG ?= config.yaml
APPLICATION ?= toffee-ut:ut
PREPARE_OPTIONS ?= {}
OUTPUT ?=
SRC ?= examples
LOOP ?= --loop
# Keep stem-dependent values recursive for each DUT target.
WORKSPACE_ARGS = resume --path "$(CWD)/" --dut "$(or $(DUT),$*)" $(if $(filter command line environment override,$(origin CFG)),--config "$(CFG)") $(if $(filter command line environment override,$(origin APPLICATION)),--app "$(APPLICATION)") $(if $(OUTPUT),--output "$(OUTPUT)") $(if $(BACKEND),--backend "$(BACKEND)")
TASK_ARGS = run "$(SRC)/$*" --root "$(WORKSPACE)" --dut "$(or $(DUT),$*)" $(if $(filter command line environment override,$(origin CFG)),--config "$(CFG)") --app "$(APPLICATION)" $(if $(TASK_NAME),--name "$(TASK_NAME)") --prepare '$(subst ','"'"',$(PREPARE_OPTIONS))' $(if $(OUTPUT),--output "$(OUTPUT)") $(if $(BACKEND),--backend "$(BACKEND)")
TASK_CMD = $(CMD) $(TASK_ARGS)

# Both targets require an explicit, nonempty task directory.
TASK_CWD = $(if $(filter command line environment,$(origin CWD)),$(strip $(CWD)))

# Workspace assets
refresh_%: ## Remove copied guide_doc and skills; restart UCAgent to refresh
	@if [ -z "$(TASK_CWD)" ]; then \
		echo "Set CWD to the full task directory before refreshing copied assets."; exit 2; \
	fi
	$(PYTHON) ucagent/scripts/refresh_workspace_assets.py --workspace "$(CWD)" --dut "$*" $(if $(filter command line environment,$(origin GUIDE_DOC_CACHE)),--guide-doc-cache "$(GUIDE_DOC_CACHE)")

# Verification
# List specialized targets first for Make versions that try patterns in order.
test_multi_%: MAX_PARALLEL_SUBS ?= 2
test_multi_%: ## Run a workflow directly with Super and Subs
	$(TASK_CMD) --stream --ui tui --mcp full --loop --multi --max-subs $(MAX_PARALLEL_SUBS) --embed-tools off --log $(ARGS)

test_with_master_%: ## Prepare a numbered Single task and connect it to MASTER_IP
	$(TASK_CMD) --stream --ui tui --mcp full $(LOOP) --connect-master $(MASTER_IP) --cmd-api $(ARGS)

test_%: ## Prepare a numbered Single task and run verification in the TUI
	$(TASK_CMD) --stream --ui tui --mcp full $(LOOP) $(ARGS)

continue_%: ## Resume a numbered task by setting CWD to its task directory
	@if [ -z "$(TASK_CWD)" ]; then \
		echo "Set CWD to the full task directory, for example WORKSPACE/task-1@DUT@$(subst :,@,$(APPLICATION))."; exit 2; \
	fi
	$(CMD) $(WORKSPACE_ARGS) $(ARGS)

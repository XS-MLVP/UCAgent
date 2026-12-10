# Formal verification workspaces and launch modes.

## Formal verification
FORMAL_DIR   := examples/Formal
FORMAL_CWD   ?= $(FORMAL_DIR)/output/workspace_$*
FORMAL_CMD = $(CMD) $(FORMAL_CWD)/ $* --application formal:formal -s -hm --tui

formal_init_%: ## Prepare a formal verification workspace
	$(PYTHON) -m ucagent prepare-workspace --application formal:formal --source "$(FORMAL_DIR)/$*" --workspace "$(FORMAL_CWD)" --dut "$*"

formal_%: formal_init_% ## Start formal verification via the Formal plugin
	$(FORMAL_CMD) --output formal_test $(ARGS)

formal_mcp_%: formal_init_% ## Start formal verification in MCP mode
	$(FORMAL_CMD) --mcp-server-no-file-tools --output formal_test --mcp-server-port 5000 --master 127.0.0.1 --export-cmd-api --use-skill --log $(ARGS)

.PHONY: clean_formal
clean_formal: ## Delete one stopped Formal workspace; requires explicit FORMAL_CWD
	@test -n "$(filter command line environment,$(origin FORMAL_CWD))" || { echo "Set FORMAL_CWD to the workspace to delete."; exit 2; }
	$(PYTHON) -m ucagent.util.workspace_cleanup project --workspace '$(subst ','"'"',$(FORMAL_CWD))'

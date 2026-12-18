# Formal verification workspaces and launch modes.

## Formal verification
FORMAL_DIR   := examples/Formal
FORMAL_SOURCE_ROOT ?= $(FORMAL_DIR)
FORMAL_CMD = $(CMD) "$(WORKSPACE)" "$*" --source "$(FORMAL_SOURCE_ROOT)/$*" --application formal:formal $(if $(TASK_NAME),--task-name "$(TASK_NAME)")

formal_init_%: ## Allocate a numbered Single task and prepare formal inputs
	$(FORMAL_CMD) --prepare-only

formal_%: ## Prepare and start a numbered formal Single task
	$(FORMAL_CMD) -s -hm --tui --output formal_test $(ARGS)

formal_mcp_%: ## Prepare and start a numbered formal task with MCP services
	$(FORMAL_CMD) -s -hm --tui --mcp-server-no-file-tools --output formal_test --mcp-server-port 5000 --master 127.0.0.1 --export-cmd-api --use-skill --log $(ARGS)

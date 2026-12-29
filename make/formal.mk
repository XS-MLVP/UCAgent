# Formal verification workspaces and launch modes.

## Formal verification
FORMAL_DIR   := examples/Formal
FORMAL_SOURCE_ROOT ?= $(FORMAL_DIR)
FORMAL_CMD = $(CMD) run "$(FORMAL_SOURCE_ROOT)/$*" --root "$(WORKSPACE)" --dut "$*" --app formal:formal $(if $(TASK_NAME),--name "$(TASK_NAME)")

formal_%: $(FORMAL_SOURCE_ROOT)/% ## Prepare and start a numbered formal Single task
	$(FORMAL_CMD) --stream --ui tui --output formal_test $(ARGS)

formal_mcp_%: $(FORMAL_SOURCE_ROOT)/% ## Prepare and start a numbered formal task with MCP services
	$(FORMAL_CMD) --stream --ui tui --mcp restricted --output formal_test --mcp-port 5000 --connect-master 127.0.0.1 --cmd-api --skills --log $(ARGS)

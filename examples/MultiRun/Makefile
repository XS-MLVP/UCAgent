PYTHON ?= python3
.DEFAULT_GOAL := help
.PHONY: help clean api_mul mcp_mul

help:
	@echo "Use make api_mul or make mcp_mul. Use make clean to remove this example's output/."

clean:
	@PYTHONPATH="../..:$${PYTHONPATH}" $(PYTHON) -B -m ucagent.util.workspace_cleanup output '$(lastword $(MAKEFILE_LIST))'

MULTIRUN_ROOT ?= examples/MultiRun/output/api
MCP_ROOT ?= examples/MultiRun/output/mcp
MCP_TIMEOUT ?= 120

api_mul:
	@session="ucagent-api-$$$$"; \
	tmux new-session -d -s "$$session" '. IFLOW_env.bash && make -C ../../ test_Adder BACKEND=langchain ARGS="--no-embed-tools --mcp-server-port -1" WORKSPACE="$(MULTIRUN_ROOT)"' && \
	tmux split-window -h -t "$$session" '. IFLOW_env.bash && make -C ../../ test_Mux BACKEND=langchain ARGS="--no-embed-tools --mcp-server-port -1" WORKSPACE="$(MULTIRUN_ROOT)"' && \
	tmux attach-session -t "$$session"


mcp_mul:
	cd ../.. && $(PYTHON) -m examples.MultiRun.mcp "$(MCP_ROOT)" --timeout "$(MCP_TIMEOUT)"

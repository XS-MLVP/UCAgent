# First try ../../ucagent.py then fallback to system installed ucagent
PYTHON ?= python3
UCAGENT_PY := $(wildcard ../../ucagent.py)

ifdef UCAGENT_PY
CMD ?= $(PYTHON) ../../ucagent.py
else
CMD ?= ucagent
endif

DUT ?= fish

default: mcp_tool

clean:
	@PYTHONPATH="../..:$${PYTHONPATH}" $(PYTHON) -B -m ucagent.util.workspace_cleanup output '$(lastword $(MAKEFILE_LIST))'

mcp_tool:
	mkdir -p output
	$(CMD) run . --root output --dut $(DUT) --config ./tools.yaml --no-loop --override runtime_options.agent_model_enabled=False --ui tui --mcp restricted --mcp-port -1 --embed-tools off --append-py-path "$(CURDIR)" --ex-tools my_tools.MyCustomTool

.PHONY: mcp_tool clean
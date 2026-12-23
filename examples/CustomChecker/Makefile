# First try ../../ucagent.py then fallback to system installed ucagent
PYTHON ?= python3
UCAGENT_PY := $(wildcard ../../ucagent.py)

ifdef UCAGENT_PY
CMD ?= $(PYTHON) ../../ucagent.py
else
CMD ?= ucagent
endif

DUT ?= fish

default: mcp_joke

clean:
	@PYTHONPATH="../..:$${PYTHONPATH}" $(PYTHON) -B -m ucagent.util.workspace_cleanup output '$(lastword $(MAKEFILE_LIST))'

mcp_joke:
	mkdir -p output
	$(CMD) output/ $(DUT) --config ./joke.yaml --no-loop --override runtime_options.agent_model_enabled=False --tui --mcp-server --mcp-server-port -1 --no-embed-tools -app "$(CURDIR)"

.PHONY: mcp_joke clean

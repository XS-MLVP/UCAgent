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
	$(CMD) output/ $(DUT) --override applications=[] -hm --tui --mcp-server-no-file-tools --no-embed-tools -app `pwd` -et my_tools.MyCustomTool

.PHONY: mcp_tool clean
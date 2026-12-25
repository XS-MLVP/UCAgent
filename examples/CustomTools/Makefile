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
	$(CMD) run --standalone output/ --dut $(DUT) --override applications=[] --ui tui --mcp restricted --embed-tools off --append-py-path `pwd` --ex-tools my_tools.MyCustomTool

.PHONY: mcp_tool clean
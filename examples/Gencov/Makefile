# Makefile for Gencov example

# First try ../../ucagent.py then fallback to system installed ucagent
PYTHON ?= python3
UCAGENT_PY := $(wildcard ../../ucagent.py)

ifdef UCAGENT_PY
CMD ?= $(PYTHON) ../../ucagent.py
else
CMD ?= ucagent
endif

.DEFAULT_GOAL := help
.PHONY: help clean
override supplied := $(foreach v,$(.VARIABLES),$(if $(filter command,$(origin $(v))),$(v)))
ifneq ($(strip $(filter-out PYTHON ARGS CMD,$(supplied))),)
$(error Unsupported variable $(filter-out PYTHON ARGS CMD,$(supplied)))
endif

help:
	@echo "Use make prepare_IFU for input only, or make gencov_IFU to launch. Use make clean to remove this example's output/."

clean:
	@PYTHONPATH="../..:$${PYTHONPATH}" $(PYTHON) -B -m ucagent.util.workspace_cleanup output '$(lastword $(MAKEFILE_LIST))'

.PHONY: FORCE
FORCE:

# Always validate the entire input, including on repeat launches.
prepare_%: FORCE
	$(PYTHON) -B GenCov/prepare.py "$*"

gencov_%: prepare_%
	$(CMD) run "output/$*" --root output --dut $* --config ./GenCov/gencov.yaml --ui tui --stream --embed-tools off --loop \
	$(ARGS)

gencov_mcp_%: prepare_%
	$(CMD) run "output/$*" --root output --dut $* --config ./GenCov/gencov.yaml --ui tui --mcp restricted --embed-tools off \
	$(ARGS)

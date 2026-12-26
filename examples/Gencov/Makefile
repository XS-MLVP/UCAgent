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
	@echo "Use make gencov_IFU. Use make clean to remove this example's output/."

clean:
	@PYTHONPATH="../..:$${PYTHONPATH}" $(PYTHON) -B -m ucagent.util.workspace_cleanup output '$(lastword $(MAKEFILE_LIST))'

output/%/gencov/check_tp_consistency.py: %
	@test ! -e "output/$*" && test ! -L "output/$*" || { echo "Inspect incomplete output/$* before retrying"; exit 1; }
	mkdir -p output
	cp -r $* output/
	mkdir -p output/$*/gencov/skeletons
	cp -r GenCov/skeletons/* output/$*/gencov/skeletons/
	@hvp_src=$$(ls $*/spec/*.hvp $*/hvp/*.hvp 2>/dev/null | head -n 1); \
	if [ -n "$$hvp_src" ]; then \
		mkdir -p output/$*/spec; \
		cp -f "$$hvp_src" "output/$*/spec/$*_verification_plan.hvp"; \
	else \
		echo "WARNING: no .hvp found under $*/spec or $*/hvp"; \
	fi
	cp GenCov/check_tp_consistency.py output/$*/gencov/

.PRECIOUS: output/%/gencov/check_tp_consistency.py
gencov_%: output/%/gencov/check_tp_consistency.py
	$(CMD) run "output/$*" --root output --dut $* --config ./GenCov/gencov.yaml --ui tui --stream --embed-tools off --loop \
	$(ARGS)

gencov_mcp_%: output/%/gencov/check_tp_consistency.py
	$(CMD) run "output/$*" --root output --dut $* --config ./GenCov/gencov.yaml --ui tui --mcp restricted --embed-tools off \
	$(ARGS)

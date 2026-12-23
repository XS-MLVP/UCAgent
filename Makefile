# UCAgent development commands and verification workflow entry points.

# Shared executables
WORKSPACE ?= workspace
PYTHON ?= python3
NODE ?= node
UCAGENT_PY := $(wildcard ucagent.py)
ifdef UCAGENT_PY
CMD ?= $(PYTHON) ucagent.py
else
CMD ?= ucagent
endif

## Development
.DEFAULT_GOAL := help
all: unittest

.PHONY: all help unittest init
help: ## Show grouped targets, common variables, and examples
	@awk 'BEGIN { FS = ":.*## "; print "Usage: make <target> [VARIABLE=value ...]"; \
		print "Replace % with the DUT name for verification, or a task number such as 2 for clean_task-%." } \
		/^## / { printf "\n%s\n", substr($$0, 4) } \
		/^[[:alnum:]_.%-]+:.*## / { printf "  %-24s %s\n", $$1, $$2 } \
		END { print "\nCommon variables: WORKSPACE, CWD, SRC, APPLICATION, PREPARE_OPTIONS, OUTPUT, CFG, BACKEND, ARGS, MAX_PARALLEL_SUBS, MASTER_IP"; \
		print "Single and Super tasks use workspace/task-N@DUT@application@workflow[@task-name]; Global uses workspace/global."; \
		print "Default workflow: toffee-ut:ut; preparation copies inputs, Picker builds with the selected simulator."; \
		print "Use LOOP= to start a single-task workspace without an automatic loop."; \
		print "\nExamples:"; \
		print "  make test_Adder"; \
		print "  make test_Adder CFG=custom.yaml"; \
		print "  make test_multi_Adder MAX_PARALLEL_SUBS=2"; \
		print "  make test_Adder BACKEND=codex"; \
		print "  make clean_task-2"; \
		print "  make as_master WORKSPACE=/tmp/ucagent_master" }' $(MAKEFILE_LIST)

unittest: ## Run the Python and JavaScript test suites
	$(PYTHON) -m pytest -q -ra tests
	$(NODE) --test tests/test_*.js

init: ## Install project dependencies
	$(PYTHON) -m pip install -r requirements.txt

# Workflow rules (keep the default target above all includes).
include make/parameters.mk
include make/workspace.mk
include make/clean.mk
include make/master.mk
-include docs/Makefile
include make/formal.mk
include make/global.mk

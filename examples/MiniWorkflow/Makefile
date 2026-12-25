# Makefile for MiniWorkflow Example

# 检测 ucagent 命令
PYTHON ?= python3
UCAGENT_PY := $(wildcard ../../ucagent.py)

ifdef UCAGENT_PY
CMD ?= $(PYTHON) ../../ucagent.py
else
CMD ?= ucagent
endif

# 默认项目名称
PROJECT ?= Calculator
ARGS ?=

.PHONY: help clean init run test

help:
	@echo "MiniWorkflow - 计算器文档生成器"
	@echo ""
	@echo "可用命令:"
	@echo "  make clean       - 清理输出目录"
	@echo "  make init        - 初始化输出目录"
	@echo "  make run         - 运行文档生成工作流"
	@echo "  make test        - 测试工具和检查器"
	@echo ""
	@echo "示例:"
	@echo "  make run         - 为 Calculator 项目生成文档"

clean:
	@PYTHONPATH="../..:$${PYTHONPATH}" $(PYTHON) -B -m ucagent.util.workspace_cleanup output '$(lastword $(MAKEFILE_LIST))'

init:
	@mkdir -p output

run: clean
	@mkdir -p output
	@echo "启动 UCAgent 工作流..."
	@echo "项目: $(PROJECT)"
	@echo ""
	@cp -r $(PROJECT) output/
	PYTHONPATH="$(CURDIR):$${PYTHONPATH:-}" $(CMD) ./output/ $(PROJECT) \
		--config ./mini.yaml \
		--guide-doc-path ./guide_doc/ \
		-s -hm --tui $(ARGS)

test:
ifdef UCAGENT_PY
	cd ../.. && python3 -m pytest -q tests/test_directed_examples.py::test_mini_workflow_assembly
else
	python3 -c "from my_tools import CountWords, ExtractSections; from my_checkers import MarkdownFormatChecker, WordCountChecker, RequiredSectionsChecker"
endif

# =============================
# Docs (MkDocs) local preview
# =============================
## Documentation
.PHONY: docs-help docs-install docs-serve docs-build docs-clean

docs-help: ## Show documentation command help
	@echo "Docs targets:"
	@echo "  make docs-install   # 安装文档构建依赖 (mkdocs/material 等)"
	@echo "  make docs-serve     # 本地预览文档, 默认 127.0.0.1:8030"
	@echo "  make docs-build     # 生成静态站点到 ../site"
	@echo "  make docs-clean     # 清理构建产物 ../site"
	@echo "  make pdf            # 同时生成用户手册和开发者手册"
	@echo "  make pdf-user       # 只生成用户手册"
	@echo "  make pdf-developer  # 只生成开发者手册"

docs-install: ## Install documentation dependencies
	pip3 install -r docs/requirements-docs.txt

docs-serve: ## Preview documentation at http://127.0.0.1:8030
	mkdocs serve -f mkdocs.yml -a 127.0.0.1:8030

docs-build: ## Build the documentation website
	mkdocs build -f mkdocs.yml

docs-clean: ## Remove the generated documentation website
	rm -rf site


# =============================
# Docs (Pandoc PDF) build
# =============================

include docs/pandoc.mk

pdf pdf-one: pdf-user pdf-developer ## Build both PDF guides

pdf-user: $(USER_PDF) ## Build the user guide
pdf-developer: $(DEVELOPER_PDF) ## Build the developer guide

pdf-clean: ## Remove both print variants of the guides
	rm -f $(foreach guide,user developer,$(DOC)-$(guide)-guide.pdf $(DOC)-$(guide)-guide-twoside.pdf)

$(USER_PDF): $(USER_SRCS)
$(DEVELOPER_PDF): $(DEVELOPER_SRCS)
$(USER_PDF) $(DEVELOPER_PDF): $(IMAGES) mkdocs.yml docs/Makefile docs/pandoc.mk $(wildcard docs/pandoc/*.lua) docs/pandoc/header.tex
	pandoc $(filter %.md,$^) $(PANDOC_FLAGS) $(PANDOC_LATEX_FLAGS) -o $@
	@echo "[INFO] Generated $@"

.PHONY: pdf pdf-one pdf-user pdf-developer pdf-clean

# =============================
# Pandoc PDF build config
# =============================

DOC := ucagent
VERSION := $(shell git describe --always --dirty --tags 2>/dev/null || git rev-parse --short HEAD)

# Each guide is one top-level MkDocs section. Read its files in navigation
# order without requiring MkDocs or Python in the Pandoc container.
guide_sources = $(shell awk -v guide='$(1)' '/^nav:/ {nav=1; next} \
  nav && /^[^[:space:]#]/ {exit} \
  nav && /^  - / {selected=($$0 == "  - " guide ":")} \
  selected && $$NF ~ /^content\/.*\.md$$/ {print "docs/" $$NF}' mkdocs.yml)
USER_SRCS := $(call guide_sources,用户手册)
DEVELOPER_SRCS := $(call guide_sources,开发者手册)

# Rebuild the PDF when screenshots change as well as when text changes.
IMAGES := $(shell find docs/content -type f \( -name "*.png" -o -name "*.jpg" -o -name "*.jpeg" -o -name "*.svg" \))

# -------- Pandoc general parameters --------
PANDOC_FLAGS += --from=markdown+table_captions+grid_tables+header_attributes+pipe_tables
PANDOC_FLAGS += --table-of-contents --toc-depth=2
PANDOC_FLAGS += --metadata-file=mkdocs.yml
PANDOC_FLAGS += --metadata=subtitle:"$(VERSION)"
PANDOC_FLAGS += --highlight-style=tango
PANDOC_FLAGS += --filter pandoc-crossref
PANDOC_FLAGS += --lua-filter=docs/pandoc/convert_md_links.lua
PANDOC_FLAGS += --lua-filter=docs/pandoc/handbook.lua
PANDOC_FLAGS += --lua-filter=docs/pandoc/auto_colwidth.lua
PANDOC_FLAGS += --lua-filter=docs/pandoc/strip_emoji_for_latex.lua

# -------- LaTeX / PDF parameters --------
# 允许通过环境变量覆盖 PDF 引擎，默认使用 xelatex；
# 在 CI 中可设置 PDF_ENGINE=tectonic 以自动拉取依赖包，避免缺包。
PDF_ENGINE ?= xelatex
PANDOC_LATEX_FLAGS += --pdf-engine=$(PDF_ENGINE)
PANDOC_LATEX_FLAGS += -V documentclass=ctexart
PANDOC_LATEX_FLAGS += -V classoption=fontset=none
PANDOC_LATEX_FLAGS += -V geometry:margin=2.2cm
PANDOC_LATEX_FLAGS += -V mainfont="Noto Serif CJK SC"
PANDOC_LATEX_FLAGS += -V CJKmainfont="Noto Serif CJK SC"
PANDOC_LATEX_FLAGS += -V CJKsansfont="Noto Sans CJK SC"
PANDOC_LATEX_FLAGS += -V colorlinks=true
PANDOC_LATEX_FLAGS += -V linkcolor=blue
PANDOC_LATEX_FLAGS += -V urlcolor=cyan
PANDOC_LATEX_FLAGS += -V citecolor=green

MONO ?= DejaVu Sans Mono
PANDOC_LATEX_FLAGS += -V monofont="$(MONO)"
PANDOC_LATEX_FLAGS += -V fontsize=11pt
PANDOC_LATEX_FLAGS += -H docs/pandoc/header.tex
PANDOC_LATEX_FLAGS += -V fig-pos=H

# -------- Twoside print (optional) --------
ifneq ($(TWOSIDE),)
	PANDOC_LATEX_FLAGS += -V twoside
	PDF_SUFFIX := -twoside
endif

USER_PDF := $(DOC)-user-guide$(PDF_SUFFIX).pdf
DEVELOPER_PDF := $(DOC)-developer-guide$(PDF_SUFFIX).pdf

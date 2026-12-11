PLUGIN := src/rtl2spec
export PYTHONPATH := $(CURDIR)/src$(if $(PYTHONPATH),:$(PYTHONPATH))

.PHONY: repo-lint template-check plugin-check test

repo-lint:
	@for script in $(PLUGIN)/scripts/*.sh; do bash -n "$$script" || exit; done
	python3 -m compileall -q $(PLUGIN) tests
	python3 -m rtl2spec.repository

template-check:
	python3 -c 'from rtl2spec.documents import TEMPLATE, PLAN_TEMPLATE, QUALITY_TEMPLATE, markdown_tokens, template_version; print(template_version()); [markdown_tokens(path.read_text(encoding="utf-8")) for path in (TEMPLATE, PLAN_TEMPLATE, QUALITY_TEMPLATE)]'

plugin-check:
	python3 -m ucagent --validate-plugin .

test:
	python3 -m pytest -q

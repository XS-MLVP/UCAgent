
# Contributing Guide

Thanks for your interest in contributing to UCAgent! This document explains how to get started, what we expect from contributors, and how to submit changes successfully.

## Before You Begin

- Review the repository documentation in `README.en.md` or `README.zh.md` to understand the project goals and setup process.
- Read the [Code of Conduct](CODE_OF_CONDUCT.md); by participating you agree to follow it.
- Ensure you can build and test the project locally before making changes.

## Ways to Contribute

- Report bugs or request features via GitHub issues. Provide clear reproduction steps and context.
- Improve documentation or examples. Even small fixes help others use the project.
- Submit pull requests (PRs) for code improvements, new features, or tooling updates.

## Workflow for Changes

- Fork the repository and create a feature branch from `main` (for example, `feature/my-update`).
- Keep each PR focused on a single topic. Separate unrelated changes into different branches.
- Write clear commit messages that explain the intent of each change.
- Update or add tests to cover your change, and ensure the test suite passes locally.
- Update relevant documentation (README, guides, examples) when behavior or usage changes.

Run `make unittest PYTHON=python` from the repository root after installing
UCAgent, pytest, and Node.js. This covers the framework and JavaScript. For
application or plugin changes, also run the affected extension's own tests.
See [test commands and dependencies](tests/README.md) for the separate
ToffeeUT command and optional integrations.

## Coding Standards

### Website Documentation

The MkDocs site uses Simplified Chinese by default and publishes English under
`/en/`. Keep each `docs/content/path/page.md` paired with an English translation
at `docs/content/path/page.en.md`. The visible 中文 / English links in the header
switch between matching pages. The site root uses the browser's first preferred
language: `zh` and `zh-*` open Chinese; all other or unavailable languages open
English. Without JavaScript, the root opens English. `/en/` always opens the
English documentation. Shared images and other assets stay alongside the
original documents.
Use language-neutral relative link targets such as `page.md`; translate the link
label and update heading fragments to match the destination language. Preserve
command syntax, public identifiers, file paths, and configuration structure;
translate explanatory comments and human-readable example text. Screenshots
may show the original interface language; explain essential steps in the text.

When adding a page, update `nav` and the English `nav_translations` in
`mkdocs.yml`. Validate both languages with:

```bash
python -m pip install -r docs/requirements-docs.txt
make docs-serve
# In another terminal, build and validate the generated site:
mkdocs build -f mkdocs.yml --strict
UCAGENT_DOCS_SITE_DIR=site python -m unittest discover -s tests -p test_docs_i18n.py
```

The existing PDF target builds the Chinese sources only.

### Implementation

- Follow existing code style and project conventions (naming, structure, comments).
- Prefer readable, maintainable solutions; add brief comments only when logic is not obvious.
- Keep dependencies minimal and document any new requirements in `requirements.txt`, `pyproject.toml`, or related files.

## Pull Requests

- Fill out the PR template completely so reviewers understand the change, scope, and testing.
- Reference related issues (e.g., `Fixes #123`) when applicable.
- Be responsive to reviewer feedback and iterate on your PR until it is ready to merge.
- By submitting a PR, you confirm that you have the right to contribute the work and that it will be released under this repository's open-source license (see `LICENSE`).

## Communication and Support

- Use GitHub Discussions or issues for questions that others may share.
- Be respectful, constructive, and patient in all interactions, consistent with our Code of Conduct.

## Contributor License Agreement (CLA)

By submitting a contribution to UCAgent, you agree that your contribution
is made under the terms of the applicable Contributor License Agreement.

- Individual contributors must agree to the Individual Contributor License Agreement ([ICLA](https://github.com/XS-MLVP/UCAgent/blob/main/CLA.md)).
- Contributions made on behalf of an organization may be covered by a Corporate Contributor License Agreement ([CCLA](https://github.com/XS-MLVP/UCAgent/blob/main/CCLA.md)).

Individuals may contribute under either the ICLA or an applicable CCLA.


We appreciate your help in improving UCAgent. Happy contributing!

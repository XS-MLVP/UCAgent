
# Documentation Builds and Contributions

These steps are for source contributors. Run every command from the repository root after creating and activating the virtual environment in [Source Installation](../01_start/00_installation.md).

## Website preview and builds (MkDocs)

```bash
make docs-install  # Install the website dependencies from docs/requirements-docs.txt
make docs-serve  # Preview at http://127.0.0.1:8030 with automatic reload on edits
```

Stop the preview with `Ctrl+C` before building:

```bash
make docs-build  # Generate the website in site/ at the repository root
mkdocs build -f mkdocs.yml --strict  # Check documentation before submitting; warnings fail the build
UCAGENT_DOCS_SITE_DIR=site python -m unittest discover -s tests -p test_docs_i18n.py
make docs-help  # List documentation Make targets
```

The preview address is set by `docs-serve` in `docs/Makefile`. To inspect the generated site, run `python -m http.server 8030 --directory site` from the repository root and visit `http://127.0.0.1:8030`. Stop with `Ctrl+C`.

`make docs-clean` deletes the generated `site/` directory and leaves source documents intact.

The test checks bilingual navigation, links, images and handbook ordering. If you set `--site-dir`, point `UCAGENT_DOCS_SITE_DIR` to the same directory. For relevant changes pushed to `main`, `.github/workflows/build-docs.yml` deploys the checked site to `gh-pages`. `build-pandoc.yml` uses Tectonic and `make pdf-one` for each handbook. The release workflow attaches both PDFs to the release.

## Choose a page type and location

Choose a [top-level section](../00_index.md) based on the reader's question:

- **Discover UCAgent** explains the problem the platform solves, why it needs a language model, and how applications and workflows fit together. Assume readers have no project or application knowledge yet.
- The **[User Guide](../user.md)** shows how to run existing applications. Organize shared operations by task lifecycle. Each application covers inputs, workflow selection and deliverables. Add new workflows to the parent application's selection table.
- The **[Developer Guide](00_index.md)** covers writing workflows, extending tools and checkers, and maintaining the framework. Link directly to relevant pages in the other guide.

Answer the question in the title before introducing an example. In a general guide, describe shared steps first. Label dependencies, paths and acceptance criteria specific to the example. A platform rule should still hold if you substitute another application.

Use [Diátaxis](https://diataxis.fr/) to choose the primary purpose of a page and [The Good Docs Project templates](https://gitlab.com/tgdp/templates) to structure it:

| Reader need | Page structure | Example |
| --- | --- | --- |
| Learn by doing | Tutorial: one goal and input set, steps, expected observations and a final check | [Verify Adder with Global](../01_start/first_verification.md) |
| Complete a task | How-to: prerequisites, steps, acceptance, recovery and which workspace to open or create | [Review a failure](../04_case/toffee_ut/review.md) |
| Look up facts | Reference: scope, fields, defaults, constraints and a minimal configuration | [ToffeeUT settings](../04_case/toffee_ut/options.md) |
| Understand why | Explanation: start from a problem, then describe responsibilities, relationships and the limits of conclusions | [Discover UCAgent](../01_start/05_architecture.md) |

Check the current CLI help, application declarations and stage definitions. Run examples in a separate workspace. Place screenshots after the relevant action and explain which fields to check and how to handle unexpected results. Use a wide terminal, crop irrelevant areas, and check readability at full size and the absence of credentials. When the UI or output format changes, review screenshots, alt text and example results together.

## Keep both languages synchronized

Content lives in `docs/content/`: Chinese pages use `name.md`, with English in `name.en.md` beside them. Update both languages when changing instructions or commands. Add new pages to the Chinese navigation in the root `mkdocs.yml`, with English labels in `nav_translations`. Internal page links use `.md` in both languages; the site plugin handles language switching.

## PDF guides (Pandoc + XeLaTeX)

The two PDFs follow the Chinese navigation for the User Guide and Developer Guide in `mkdocs.yml`. Each starts with an overview whose first heading supplies the book title, followed by numbered chapters. The homepage and introduction are separate. Links within a guide jump to sections in that PDF. Links to the other guide, the introduction and downloads use the website's `site_url`.

List each page once with a path like `content/path/page.md` at the end of the line. Give each page one level-one heading so that chapter links and relative image paths resolve correctly.

Install these additional dependencies:

- Pandoc and `pandoc-crossref` (the build invokes this filter, so it must be on `PATH`);
- XeLaTeX, including `ctexart` and the TeX packages used by `docs/pandoc/header.tex`;
- The `Noto Serif CJK SC` and `Noto Sans CJK SC` fonts and the default monospace font, `DejaVu Sans Mono`.

```bash
make pdf  # Build both guides; make pdf-one does the same
make pdf-user  # Only ucagent-user-guide.pdf
make pdf-developer  # Only ucagent-developer-guide.pdf
make MONO="JetBrains Mono" pdf  # Use an installed alternative monospace font
make TWOSIDE=1 pdf  # Build both guides with the -twoside.pdf suffix
```

If a changed build option reports an up-to-date file, use `make -B pdf MONO="JetBrains Mono"` to force regeneration. `PDF_ENGINE` overrides the default `xelatex`; an alternative engine still needs the required fonts and TeX packages.

`make pdf-clean` removes both one-sided and two-sided PDFs for these guides.

## Troubleshooting

- Missing `mkdocs`: Activate the virtual environment and run `make docs-install` again.
- Missing fonts: Install Noto CJK fonts; install the monospace font or set `MONO` to an installed alternative.
- Missing `xelatex`, `ctexart`, or other TeX packages: Complete the TeX Live/XeLaTeX installation and install the packages named in the error.
- Missing or incompatible `pandoc-crossref`: Install a filter version compatible with your Pandoc and ensure it is on `PATH`.

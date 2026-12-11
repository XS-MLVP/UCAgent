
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
make docs-help  # List documentation Make targets
```

The preview address is set by `docs-serve` in `docs/Makefile`. To inspect the generated site, run `python -m http.server 8030 --directory site` from the repository root and visit `http://127.0.0.1:8030`. Stop with `Ctrl+C`.

`make docs-clean` deletes the generated `site/` directory and leaves source documents intact.

## Keep both languages synchronized

Content lives in `docs/content/`: Chinese pages use `name.md`, with English in `name.en.md` beside them. Update both languages when changing instructions or commands. Add new pages to the Chinese navigation in the root `mkdocs.yml`, with English labels in `nav_translations`. Internal page links use `.md` in both languages; the site plugin handles language switching.

## PDF manual (Pandoc + XeLaTeX)

The PDF build uses `docs/pandoc.mk` and combines Chinese Markdown under `docs/content/` in path order, excluding `.en.md` files. Install these additional dependencies:

- Pandoc and `pandoc-crossref` (the build invokes this filter, so it must be on `PATH`);
- XeLaTeX, including `ctexart` and the TeX packages used by `docs/pandoc/header.tex`;
- The `Noto Serif CJK SC` font and the default monospace font, `DejaVu Sans Mono`.

```bash
make pdf  # Generate ucagent-doc.pdf in the repository root
make pdf-one  # Equivalent entry point for pdf
make MONO="JetBrains Mono" pdf  # Use an installed alternative monospace font
make TWOSIDE=1 pdf  # Generate ucagent-doc-twoside.pdf for two-sided printing
```

If a changed build option reports an up-to-date file, use `make -B pdf MONO="JetBrains Mono"` to force regeneration. `PDF_ENGINE` overrides the default `xelatex`; an alternative engine still needs the required fonts and TeX packages.

Use `make pdf-clean` to clean up. It removes root-level `ucagent-doc*.pdf/.tex`, plus `*.aux`, `*.log`, `*.out`, `*.toc`, `*.lof`, and `*.lot`. Check for files you need to retain before running it.

## Troubleshooting

- Missing `mkdocs`: Activate the virtual environment and run `make docs-install` again.
- Missing fonts: Install Noto CJK fonts; install the monospace font or set `MONO` to an installed alternative.
- Missing `xelatex`, `ctexart`, or other TeX packages: Complete the TeX Live/XeLaTeX installation and install the packages named in the error.
- Missing or incompatible `pandoc-crossref`: Install a filter version compatible with your Pandoc and ensure it is on `PATH`.


# 文档构建与贡献

以下操作面向源码贡献者，均在仓库根目录执行。先按[源码安装](../01_start/00_installation.md)创建并激活虚拟环境。

## 网站预览与构建（MkDocs）

```bash
make docs-install  # 安装 docs/requirements-docs.txt 中的网站构建依赖
make docs-serve  # 在 http://127.0.0.1:8030 预览，修改文档后自动刷新
```

按 `Ctrl+C` 停止预览后，再执行构建：

```bash
make docs-build  # 生成仓库根目录下的 site/ 网站
mkdocs build -f mkdocs.yml --strict  # 提交前检查文档，警告也会导致构建失败
make docs-help  # 查看文档相关 Make 目标
```

预览地址由 `docs/Makefile` 的 `docs-serve` 目标指定。要检查生成的网站，可在仓库根目录运行 `python -m http.server 8030 --directory site`，然后访问 `http://127.0.0.1:8030`；按 `Ctrl+C` 停止。

`make docs-clean` 删除生成的 `site/`，不会删除文档源文件。

## 中英文同步

内容位于 `docs/content/`，中文使用 `name.md`，英文使用同目录下的 `name.en.md`。修改用户步骤或命令时同步更新两种语言。新增页面时，在根目录 `mkdocs.yml` 中添加中文导航及 `nav_translations` 的英文名称；两种语言的内部页面链接沿用 `.md`，由站点插件处理语言切换。

## PDF 手册（Pandoc + XeLaTeX）

PDF 构建使用 `docs/pandoc.mk`，按路径排序汇总 `docs/content/` 下的中文 Markdown，不包含 `.en.md` 文件。它还需要单独安装：

- Pandoc 与 `pandoc-crossref`（当前构建会调用该过滤器，必须在 `PATH` 中）；
- XeLaTeX，以及 `ctexart` 和 `docs/pandoc/header.tex` 使用的 TeX 包；
- 中文字体 `Noto Serif CJK SC` 和默认等宽字体 `DejaVu Sans Mono`。

```bash
make pdf  # 生成根目录下的 ucagent-doc.pdf
make pdf-one  # pdf 的等价入口
make MONO="JetBrains Mono" pdf  # 使用已安装的替代等宽字体
make TWOSIDE=1 pdf  # 生成双面排版的 ucagent-doc-twoside.pdf
```

若更换字体等构建参数后提示文件已是最新，可使用 `make -B pdf MONO="JetBrains Mono"` 强制重新生成。`PDF_ENGINE` 可覆盖默认的 `xelatex`；替换引擎时仍需满足字体及 TeX 依赖。

清理使用 `make pdf-clean`。该目标会删除仓库根目录下的 `ucagent-doc*.pdf/.tex`，以及 `*.aux`、`*.log`、`*.out`、`*.toc`、`*.lof`、`*.lot`；执行前确认没有需要保留的同名文件。

## 常见问题

- 找不到 `mkdocs`：激活虚拟环境，重新执行 `make docs-install`。
- 缺少中文字体：安装包含 Noto CJK 的字体包；等宽字体缺失时安装该字体或通过 `MONO` 指定已安装字体。
- 找不到 `xelatex`、`ctexart` 或其他 TeX 包：补齐 TeX Live/XeLaTeX 环境及报错指出的包。
- 找不到 `pandoc-crossref` 或版本不匹配：安装与当前 Pandoc 匹配的过滤器，并确认它在 `PATH` 中。

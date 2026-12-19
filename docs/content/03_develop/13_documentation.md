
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
UCAGENT_DOCS_SITE_DIR=site python -m unittest discover -s tests -p test_docs_i18n.py
make docs-help  # 查看文档相关 Make 目标
```

预览地址由 `docs/Makefile` 的 `docs-serve` 目标指定。要检查生成的网站，可在仓库根目录运行 `python -m http.server 8030 --directory site`，然后访问 `http://127.0.0.1:8030`；按 `Ctrl+C` 停止。

`make docs-clean` 删除生成的 `site/`，不会删除文档源文件。

上面的测试检查双语导航、链接、图片和手册顺序。若构建时使用 `--site-dir`，把 `UCAGENT_DOCS_SITE_DIR` 指向同一目录。`.github/workflows/build-docs.yml` 在相关改动合入 `main` 且检查通过后把站点部署到 `gh-pages`。PDF 由 `build-pandoc.yml` 使用 Tectonic 分册执行 `make pdf-one`，发布流程将两册附到 Release。

## 选择页面类型与位置

按读者的问题选择[顶栏栏目](../00_index.md)：

- **认识 UCAgent** 回答平台解决什么问题、为什么需要大模型、应用与工作流是什么关系。读者无需先了解某个应用或准备项目。
- **[用户手册](../user.md)** 讲如何用现有应用完成任务。通用操作按任务生命周期组织；各应用集中说明输入、工作流选择和交付。新增工作流先在所属应用的选择表中给出入口。
- **[开发者手册](00_index.md)** 讲如何编写工作流、扩展工具和检查器，以及如何维护框架。跨册引用直接链接到对应页面。

先用首段回答标题里的问题，再引入示例。通用指南先写各应用共用的步骤，把特定应用的依赖、目录和验收要求标在对应示例中。把示例换成另一个应用后仍然成立的，才适合作为平台规则。

按 [Diátaxis](https://diataxis.fr/) 确定一页的主要目的，再参考 [The Good Docs Project 模板](https://gitlab.com/tgdp/templates)组织内容：

| 读者需求 | 页面写法 | 示例 |
| --- | --- | --- |
| 跟着学一次 | 教程：一个目标、一套输入，依次给出操作、预期现象和最终核对方法 | [首次验证 Adder](../01_start/first_verification.md) |
| 完成一项任务 | 操作指南：适用条件、步骤、验收、失败后的下一步；交代沿用或新建哪个工作区 | [复核失败](../04_case/toffee_ut/review.md) |
| 查询确定事实 | 参考：按作用域列出字段、默认值、约束和最小配置 | [ToffeeUT 设置](../04_case/toffee_ut/options.md) |
| 理解原因 | 原理解释：从工程问题出发，说明职责、关系和结论边界 | [认识 UCAgent](../01_start/05_architecture.md) |

对照当前命令帮助、应用声明和阶段定义核实步骤。在独立工作区实跑示例，截图紧跟操作，正文说明要核对的字段和异常分支。终端留足列宽，裁去无关区域，检查放大后可读且不含凭据。更新界面或结果格式时，同时重新核对截图、替代文字和示例结果。

## 中英文同步

内容位于 `docs/content/`，中文使用 `name.md`，英文使用同目录下的 `name.en.md`。修改用户步骤或命令时同步更新两种语言。新增页面时，在根目录 `mkdocs.yml` 中添加中文导航及 `nav_translations` 的英文名称；两种语言的内部页面链接沿用 `.md`，由站点插件处理语言切换。

## PDF 手册（Pandoc + XeLaTeX）

两册 PDF 分别采用 `mkdocs.yml` 中用户手册和开发者手册的中文目录。每册第一项为导航页，其一级标题用作书名；其后的编号条目是章节。首页和产品介绍独立于两册。册内链接跳到对应章节，跨册链接、产品介绍和附件指向 `site_url` 下的网页或文件。

每个页面只在导航中列一次，行尾保留 `content/path/page.md` 形式的路径。每页保留一个一级标题，便于定位章节链接和相对路径图片。

另需安装：

- Pandoc 与 `pandoc-crossref`（当前构建会调用该过滤器，必须在 `PATH` 中）；
- XeLaTeX，以及 `ctexart` 和 `docs/pandoc/header.tex` 使用的 TeX 包；
- 中文字体 `Noto Serif CJK SC`、`Noto Sans CJK SC` 和默认等宽字体 `DejaVu Sans Mono`。

```bash
make pdf  # 生成两册，也可用 make pdf-one
make pdf-user  # 只生成 ucagent-user-guide.pdf
make pdf-developer  # 只生成 ucagent-developer-guide.pdf
make MONO="JetBrains Mono" pdf  # 使用已安装的替代等宽字体
make TWOSIDE=1 pdf  # 两册分别生成以 -twoside.pdf 结尾的双面版
```

若更换字体等构建参数后提示文件已是最新，可使用 `make -B pdf MONO="JetBrains Mono"` 强制重新生成。`PDF_ENGINE` 可覆盖默认的 `xelatex`；替换引擎时仍需满足字体及 TeX 依赖。

`make pdf-clean` 删除这两册的单面和双面 PDF。

## 常见问题

- 找不到 `mkdocs`：激活虚拟环境，重新执行 `make docs-install`。
- 缺少中文字体：安装包含 Noto CJK 的字体包；等宽字体缺失时安装该字体或通过 `MONO` 指定已安装字体。
- 找不到 `xelatex`、`ctexart` 或其他 TeX 包：补齐 TeX Live/XeLaTeX 环境及报错指出的包。
- 找不到 `pandoc-crossref` 或版本不匹配：安装与当前 Pandoc 匹配的过滤器，并确认它在 `PATH` 中。

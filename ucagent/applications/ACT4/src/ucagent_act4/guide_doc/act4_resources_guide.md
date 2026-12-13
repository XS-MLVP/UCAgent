
# ACT4 输入资源与输出目录

## 1. 准备固定版本的输入

在 `prepare_resources` 调用 `Check(stage_args={"action":"prepare"})`。
已有输入保持不变；默认目录缺失时先复用共享来源，再寻找既有输出中的完整、干净、版本匹配的
checkout，最后才下载。不要自行重复 clone、复制整个规范库或更新共享仓库。
准备通过后调用 `Complete`；后续运行继续使用记录的提交，不把缓存版本称为“上游最新”。
下载失败看 `StdCheck` 和当前资源目录中的日志，补充可访问的固定版本输入后重试。

使用 `ACT4Resources(action="status")` 获取各输入的位置和来源。
`list` 列出目录，`read` 返回带起始行与总行数的 UTF-8 文本；`limit` 为 1–200。列表截断时进入更具体的子目录，阅读截断时按 `start_line` 继续。
生成工作流的 `ACT4Resources` 只读取 `manual`，独立 ISA 计划只用规范和用户范围。完成 `import_asset_sources` 后，从可写的 `riscv-arch-test/` 读取选定测试资产。香山可通过 `ACT4Resources` 读取任务配置中的 ACT、香山及本地输入。
不向共享来源写测试、缓存、虚拟环境或日志。

## 2. 引用必要的原始文件

需要 `reference_files` 的工作区相对路径时，仅保留实际引用的 ISA 文件，不复制整个仓库。
下面是一段完整的操作示例；文件名应先根据实际目录确认：

```text
ACT4Resources(action="status")
ACT4Resources(action="list", resource="manual", path="src/priv")
ACT4Resources(action="read", resource="manual", path="src/priv/sstc.adoc", start_line=1, limit=100)
ACT4Resources(action="snapshot", resource="manual", path="src/priv/sstc.adoc")
```

若最后一步返回 `act4_assets/intermediate/Sstc/resources/references/manual/src/priv/sstc.adoc`，
在 ISA 计划的 `reference_files` 和 `reference_scope` 中使用这一确切路径，并选择实际阅读的行范围。
继续遵循 `guide_doc/act4_extension_review_guide.md` 的完整 ISA 计划契约。
保留文件与原始输入不一致时，不覆盖已引用证据，重新选择稳定来源并开始新一轮运行。
生成流程的 provenance 仍记录原始规范内的 `source_path`；资源状态中的绝对位置用于说明原始来源，
规范副本和 metadata 副本按当前阶段的指定路径保存。

## 3. 交付与过程资料分离

`{OUT}` 是本轮的工作区相对输出目录。按所选工作流查找结果：

| 工作流 | `{OUT}/` | `{OUT}/intermediate/{DUT}/` |
| --- | --- | --- |
| 生成 | `final.md`、`changes.patch`、`{DUT}-expert-review.zip`；有源码改动时另有 `prs/PR-01/` 等草案 | `resources/`、`environment/`、`inputs/`、`review/`、`review-results/`、`reports/`、各验证收据 |
| 香山交付 | `final.md`、`{DUT}-kunminghu-v3.tar.gz`、`delivery/` | `resources/`、`environment/`、`handoff/`（配置、构建副本、执行日志及收据） |

生成补丁相对于本轮导入基线，只包含验收后的 ACT 贡献源码。`final.md` 链接过程资料，审核包携带可离线复核的关键收据；完整日志和覆盖数据库留在工作区。
香山交付包只含接收方需要的源码、构建环境、二进制、索引与操作指南，不混入本轮日志和审查收据。

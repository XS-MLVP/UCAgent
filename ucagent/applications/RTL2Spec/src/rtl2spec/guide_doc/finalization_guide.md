
# 最终验收与交付

在模型、索引、设计文档、验证计划、质量报告和 semantic_review.json 已完成后调用 finalize/generic_finalize。工具执行字段、精确端口、追溯关系、源码位置、质量报告六个固定区块、模型与生成视图一致性和复核记录检查，自动更新质量报告中的验收区块，并生成 validation.json。若 manifest 的 generation_status 为 partial，验收前须在开放项表保留 `OPEN-GENERATION-PARTIAL`（Open 或 Deferred），并在质量报告说明生成失败的范围和受限结论。

交付前核对 `model_version`、`tool_sha256` 和评审包 `DVSpec/Extensions/delivery.md`。复核用途统计不能当作证明。交付时分别说明 `checks.ok`（文档一致性）、`checks.extraction`（赋值与知识库候选）、`checks.planning`（计划缺口和实施条件）和 `checks.source_review`（复核证据与开放项）。`partial` 是限制提示，不等于文档损坏。不得把 `Unrun` 写成通过，也不得手改自动验收区块。

有 `checks.specification_review` 时，核对输入文件、初始来源与未决项的数量。差异见模型 `issues` 和设计附录的同号 `OPEN-*`；没有登记冲突也不代表实现符合规格。

成功后记录阶段日志并 Complete。无需依次重复 validate、lint、Check，也无需把工具结果手工抄回报告。若之后改动交付物，原验收记录会失效；按诊断处理，模型变动时先重新生成计划与索引，更新设计和元数据后重新 review，填写工具指出的受影响行为，最后重新 finalize。

## 发送专家评审包

确认设计文档能直接显示 `diagrams/` 下的图片；若缺失或与图源不符，核对围栏后重跑 metadata/generic_metadata 并重新复核。有待补图项时，从 ZIP 首页进入 `figures/README.md` 查看参考草图 SVG 和可编辑图源；设计文档的补图表后可展开草图源。启用正式图导出时，在同一索引中分开查看正式图与参考草图。不要手工补画 SVG，也不把草图作为执行证据。

同一次 finalize 会生成 `{OUT}/{DUT}_ExpertReview.zip`。Complete 通过后只需发送该 ZIP，不发送工作区。正式文档只有 `{OUT}/{DUT}_design_document_zh.md` 和 `{OUT}/{DUT}_verification_plan_zh.md`，不要另写副本。专家解压到空目录，从 `README.md` 进入这两份原件，通过 `{DUT}_trace.md` 定位 `{DUT}_model.yaml` 中的记录，按需查看质量报告、复核记录、端口、RTL 和图册等评审附件；源位置以解压目录为根。`SHA256SUMS` 用于离线核对每个文件，`expert_review.json` 留在工作区。若 ZIP 缺失、损坏或与本次验收不一致，重新执行对应的 finalize，不手工修补 ZIP 或校验记录。

包内保持工作区的相对路径，附用于核对的 HDL/Scala 源文件和可用的项目许可证，不打包日志、配置环境、密钥或整个输入目录。若有初始资料，另附 `initial-spec/index.json`、可读文字快照和 `spec-review/intent.yaml`；不要自行补入原始二进制文件。FM-Agent 的 `specs/` 单独交付。发送前确认接收方有权查看源码和初始资料。

## 可选模块规格交付

启用自动模块规格准备时，建模阶段已将发现的全部 `*_spec.md` 原样复制到 `{OUT}/specs/`，保留相对 `extracted_functions/` 的层级、文件名和字节。各阶段参考清单指向 `{OUT}-fmagent/fm_agent/` 原生副本；有 info 时须读取，但不随 spec 另行复制。没有 spec 时保留空的 specs 目录，不生成占位文件；空白或任意正文不会触发内容门槛，不修订其正文。

此交付不属于 validation.json 或质量报告的 spec 一致性签核，原中文文档验收标准不变。关闭准备功能时不创建 specs。启用后的附加完整目录示例：

```text
outputs/specs/
  parent/Module_spec.md
  child/Module_spec.md
outputs-fmagent/
  pipeline.log
  fm_agent/
    extracted_functions/
      parent/Module_spec.md
      parent/Module_info.md
      child/Module_spec.md
  .codegraph/
```

pipeline.log、info 和 .codegraph 仅在实际存在时保留。原生目录已永久迁出，不会在任务结束时搬回输入项目。复制失败必须按操作诊断处理，不能将部分目录宣称为完整导出。

## 完整交付目录示例

```text
outputs/
  ExampleBlock_model.yaml
  ExampleBlock_trace.md
  ExampleBlock_design_document_zh.md
  ExampleBlock_verification_plan_zh.md
  ExampleBlock_document_quality_review.md
  semantic_review.json
  validation.json
  ExampleBlock_ExpertReview.zip
  expert_review.json
  evidence/
    ExampleBlock.sv
    ExampleBlock.preprocessed.sv
    source_map.json
    ports.csv
    ports.md
    manifest.json
  logs/
    actions.jsonl
    stages.jsonl
```

两类输入都交付预处理视图，只有通用输入交付 `source_map.json`。validation.json 保存模块、配置、工作流、插件与模板版本、完成时间、实际检查结果和最终工件摘要。logs/actions.jsonl 保存实际命令的开始时间、耗时和退出结果，不记录敏感配置或原始模型输出。阶段完成后，logs/stages.jsonl 记录该阶段的实际起止时间和总耗时。

生成与验收完成不表示功能已签核。自动验收区块保留动态验证与形式化的 Unrun；不得将复核记录、生成成功或文档检查通过改写为 Proved/Closed。

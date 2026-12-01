
# 专家审核包

最终报告、补丁及证据检查通过后，Check 或 Complete 自动在 `{OUT}/{DUT}-expert-review.zip` 发布审核包，无需另行收集文件。只发送最终阶段完成时的包。包是可离线阅读的快照，不是可直接运行的仓库，也不改变验证范围。

例如 `Zicfiss-expert-review.zip` 的审阅入口是 `README.md`。从 `final.md` 查看贡献范围和补丁基线，从 `intermediate/Zicfiss/review-results/final.md` 查看未解决的问题，从 `sources/` 阅读本轮修改后仍存在的 ACT4 源文件。以 `changes.patch` 查看完整差异（包括删除）；无改动时补丁为空。只有已验证的独立依赖补丁才出现在 `dependency-patches/`。

解压后可运行 `sha256sum -c SHA256SUMS` 核对文件。报告链接到的原始日志、覆盖数据库、本地输入和工具留在工作区，按需单独提供。如果打包失败，先处理指出的缺失文件或摘要不一致，重新验证改动后重试最终阶段；不要手写压缩包或收据。

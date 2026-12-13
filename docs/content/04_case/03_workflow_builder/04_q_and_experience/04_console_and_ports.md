
# 控制台与端口问题

## `Address already in use`

**现象**：运行 `make eval-ui` 时提示默认地址 `127.0.0.1:8765` 已被占用。

**原因**：同一端口已经有控制台或其他程序监听。HTTP 服务不能重复绑定同一地址端口。

**确认**：

```bash
# Linux
ss -ltnp | grep ':8765'
# macOS
lsof -nP -iTCP:8765 -sTCP:LISTEN
```

服务会先探测已有控制台的 `/api/meta`。若它服务同一工作区，命令打印已有地址并退出，可以直接打开。若是另一工作区或其他程序，选择空闲端口，例如 `make eval-ui WS=/path/to/workspace EVAL_UI_PORT=8766`。

## 审批完成后怎样释放端口

回到启动 `make ... eval-ui` 的终端按 `Ctrl+C`。服务退出后再次用 `ss` 或 `lsof` 确认。若终端已经丢失，先根据 PID 确认进程确实是本项目控制台，再发送正常终止信号。

## 找不到计划或报告

控制台根是 Makefile 的 `WFB_WORKSPACE`，默认取 `WS`。从该工作区查找 `wfgen/workflow_implementation_plan.md`、`wfgen/{requirements_manifest,input_example_manifest,workflow_build}.yaml`、`eval/incremental_report.json` 和 `eval/applied_changes.json`，不要从 Builder 源码或生成的 `workflow/` 内寻找这些外层文件。

## 构建设计页面结构不正确

固定格式 YAML/JSON 使用结构解析，Markdown 计划按阶段标记和标题解析；没有固定格式的文件显示全文。解析失败时应显示错误和原始文本，不能渲染成空页面。导航属于当前文档，应位于固定基本信息下方，正文独立滚动。

## 删除版本记录提示不可变

版本列表的删除会留下隐藏标记和审计，不动正式文件与归档。历史归档的删除是另一项操作，要求理由并核对备份路径与哈希；文件删除后保留路径、哈希和删除信息，不能再通过该记录恢复。若删除失败，查看所选版本是否原本有归档、文件是否仍在且哈希匹配。

## 结构化编辑怎样生效

构建设计可编辑三个 YAML 的允许字段和实现计划末条阶段记录的正文。校验可以先于保存；只有保存会写文件。后端重新校验字段、正文、跨文件引用及 SHA-256；状态为 `running` 或 `invalid` 时禁止保存，应先停止实例或修复状态，然后刷新。

## 页面空白或数据来自错误工作区

先请求 `/api/meta`，核对 `result.service` 是 `workflow-evaluation-review`，并比较 `result.workspace` 与启动命令。浏览器旧标签可能还连着另一端口。再检查 `/api/state` 和后台 HTTP 状态。

## revision conflict

`revision conflict` 表示文件 SHA-256 已与打开草稿时不同；保存 API 返回 HTTP 400。先保留未提交的内容，刷新并比较新版本，再重新应用需要的字段。不要覆盖 Agent 新追加的阶段记录。

## 筛选和批量操作

批量审批提交已选 ID。搜索或切换严重程度可能只隐藏已选项，不会清除选择；若只审批当前筛选结果，先清空选择，再勾选可见记录。已审批包含批准、拒绝、暂缓；未审批表示没有决定。提交后刷新并核对各条目的决定。

## 后台进程管理

启动终端按 `Ctrl+C` 是首选退出方式。终端丢失时用 `ss` 或 `lsof` 找 PID，核对命令行和工作区后发送 `TERM`。退出后确认该控制台的端口释放；浏览器标签本身不会停止服务。

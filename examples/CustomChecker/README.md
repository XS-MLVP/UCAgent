
## 自定义 Checker 示例

UCAgent 内置了常用的 Checker，但在真实项目中往往需要额外的业务规则。本示例演示如何编写自定义 Python Checker、将其注入到 UCAgent，并通过 MCP 流程完成验证。

示例目录结构：

- [`my_checker.py`](my_checker.py)：示例 Checker 实现，定义了 `MyChecker` 类。
- [`joke.yaml`](joke.yaml)：任务配置，用 `my_checker.MyChecker` 注册 Checker。
- [`Makefile`](Makefile)：启动示例的入口。
- `joke.md`：运行时在 workspace 根目录编写的待检查文本。

`--append-py-path`（简写 `-app`）将指定目录或 Python 文件所在的目录加入模块搜索路径，使任务配置能导入自定义实现。


### Checker 要求

- 从 `ucagent` 导入并继承 `Checker`。自定义 `__init__` 必须调用 `super().__init__()`，再保存 YAML 传入的参数。
- 实现 `do_check(self, is_complete=False, **kwargs)` 并用 docstring 说明检测目标。返回 `(通过与否, 结果)`；第一项是 `bool`，第二项可用字符串、字典或列表描述结果。


#### 示例

定义一个判断文件中是否有Jimmy字符串的检查器：

```python
#coding=utf-8

from ucagent import Checker

class MyChecker(Checker):
    """Check a short text about Jimmy."""

    def __init__(self, joke_file, word_count_min, word_count_max, **kwargs):
        """Store the workspace-relative path and length limits from YAML."""
        super().__init__()
        self.joke_file = joke_file
        self.word_count_min = word_count_min
        self.word_count_max = word_count_max
        self.set_human_check_needed(kwargs.get("need_human_check", False))

    def do_check(self, is_complete=False, **kwargs) -> tuple[bool, dict]:
        """Check that the joke mentions Jimmy and meets the length limits."""
        joke_path = self.get_path(self.joke_file)
        try:
            with open(joke_path, 'r', encoding='utf-8') as f:
                joke = f.read().strip()
            if "jimmy" not in joke.lower():
                return False, {"error": "The joke must mention Jimmy."}
            if len(joke) < self.word_count_min:
                return False, {"error": f"Joke is too short. Min word count is {self.word_count_min}."}
            if len(joke) > self.word_count_max:
                return False, {"error": f"Joke is too long. Max word count is {self.word_count_max}."}
            return True, {"joke": joke}
        except (OSError, UnicodeError) as e:
            return False, {"error": str(e)}
```

### 使用步骤

1. 将上面的类实现保存为新目录中的 `my_checker.py`。仓库中的旧示例没有调用基类构造函数，直接加载会在 Checker 初始化时报错。
2. 在 `joke.yaml` 中配置 Checker 名称及其参数，例如目标文件、最小/最大字数及是否需要人工确认。
3. 从本目录开始，用新工作区启动 TUI 和 MCP 服务。把 `<checker_directory>` 换成第 1 步的目录：

    ```bash
    example_dir="$PWD"
    cd "<checker_directory>" || exit 1
    workspace=$(mktemp -d)
    ucagent "$workspace" UFO --config "$example_dir/joke.yaml" --append-py-path "$PWD" \
      --backend blank --tui --mcp-server --mcp-server-port -1
    ```

4. 在 workspace 根目录创建 `joke.md`，然后在 TUI 控制台执行 `tool_invoke Check`。根据输出结果修改 `joke.md`，验证不同输入。

本目录 Makefile 的 `mcp_joke` 会先清空 `output/` 下的非隐藏内容，并从本目录加载旧 Checker。使用上述命令可验证新实现并保留已有结果。

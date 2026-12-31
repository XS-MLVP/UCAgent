"""Agent tool for compiling and checking the synchronized UVM testbench."""

from concurrent.futures import Future
from pathlib import Path
from tempfile import mkdtemp
from threading import Thread

from pydantic import BaseModel, Field
from ucagent import BaseReadWrite, ManagerTool

from ..utils.runner import compile_fingerprint, load_compile_config
from ..utils.sync_compile import _BUILD_DIR, _LOG, _SESSIONS, _compile, _compile_status, _lock, _pending


class CompileUvmSyncArgs(BaseModel):
    retry: bool = Field(default=False, description="Start a fresh compile after the previous attempt ends.")


class CompileUvmSync(ManagerTool, BaseReadWrite):
    name: str = "CompileUvmSync"
    description: str = "Read the existing run.yaml without modifying it. Start or poll a full compile of the synchronized UVM testbench. Does not run simulation."
    args_schema: type[BaseModel] = CompileUvmSyncArgs
    manager: object = None

    def bind(self, manager):
        self.manager = manager
        self.init_base_rw(str(manager.workspace), list(manager.cfg.write_dirs), list(manager.cfg.un_write_dirs))
        return self

    def _save(self, key: str, session: dict) -> None:
        self.manager.set_data(key, session)
        self.manager.save_stage_info()

    def _run(self, retry: bool = False) -> str:
        workspace = Path(self.workspace).resolve()
        project = workspace / self.manager.agent.output_dir
        try:
            key = _SESSIONS.get(self.manager.get_current_stage().name)
            if key is None:
                raise ValueError("请在同步或补充测试用例阶段调用 CompileUvmSync")
            root = project / _BUILD_DIR
            writable, reason, _ = self.check_dir(root.relative_to(workspace).as_posix(),
                                                  for_write=True, allow_missing=True)
            if not writable:
                raise ValueError(reason)
            with _lock:
                session = self.manager.get_data(key)
                if session and (not retry or (root / session["directory"]) in _pending):
                    status, message = _compile_status(
                        project, session, lambda current: self._save(key, current), workspace=workspace,
                    )
                    if status == "running" or not retry:
                        return message
                config = load_compile_config(project)
                fingerprint = compile_fingerprint(project, config)
                root.mkdir(parents=True, exist_ok=True)
                directory = Path(mkdtemp(prefix="compile-", dir=root))
                future = Future()
                self._save(key, {"directory": directory.name, "fingerprint": fingerprint})
                _pending[directory] = future
                try:
                    Thread(target=_compile, args=(project, directory, config, fingerprint, future), daemon=True).start()
                except RuntimeError:
                    _pending.pop(directory)
                    raise
                log = (directory / _LOG).relative_to(workspace)
                return f"已启动完整 UVM 环境编译。请用 CompileUvmSync 查询结果。日志：{log}"
        except (OSError, RuntimeError, ValueError) as error:
            return f"无法编译当前 UVM 环境：{error}"

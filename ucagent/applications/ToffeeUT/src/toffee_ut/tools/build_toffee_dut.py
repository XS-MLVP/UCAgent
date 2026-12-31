"""The BuildToffeeDUT tool and its explicit build arguments."""
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ucagent import UCTool

from ..simulation.dut_build import BuildInputError, Simulator, build_dut
from ..simulation.build_receipts import validate_package_receipts
from ..workspace.layout import project_layout
from ..workspace.paths import local_path
from ..workspace.project_setup import check_layout, has_layout
from ..workspace.write_permissions import require_writable


class BuildArgs(BaseModel):
    """Select existing workspace RTL, not shell commands or arbitrary build flags."""

    model_config = ConfigDict(extra="forbid")
    source_file: str | None = Field(default=None, description="Workspace-relative .v/.sv source (or complete .fir for GSim). Omit all arguments to use the registered recipe.")
    top: str | None = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$", description="Top name; defaults to duts.<DUT>.top in ucv.json, then the DUT name. For GSim it must match the FIRRTL circuit.")
    simulator: Simulator | None = Field(default=None, description="Omit to use the registered recipe or task simulator; unconfigured builds use Verilator.")
    filelist: list[str] = Field(default_factory=list, description="Additional explicit workspace-relative .v/.sv dependencies.")
    jobs: int = Field(default=2, ge=1, le=32, description="Native build parallelism.")
    build_timeout: int | None = Field(default=None, ge=1, le=14400, strict=True, description="Positive native build budget in seconds, at most 14400; null uses the configured ut_timeout. Independent of test budgets. Ask the operator for a sufficient call window before a long build.")
    timing: bool = Field(default=False, strict=True, description="Allow RTL delays during Verilator compilation; does not modify RTL.")
    rtl_defines: list[str] = Field(default_factory=list, description="Unique NAME or NAME=VALUE RTL macros for both frontend and simulator; values must be safe single-token literals.")
    include_dirs: list[str] = Field(default_factory=list, description="Workspace-relative include directories; files and linked inputs must remain inside the workspace and are fingerprinted before/after building.")


def registered_build(cfg):
    """Read the operator's recipe from resolved configuration, if supplied."""
    runtime = cfg.get_value("runtime_options", None)
    recipe = runtime.get_value("ut_native_build_recipe", None) if runtime is not None else None
    if recipe is None:
        return None
    if hasattr(recipe, "as_dict"):
        recipe = recipe.as_dict()
    simulator = runtime.get_value("ut_simulator", None)
    if isinstance(recipe, dict):
        recipe = {**recipe, "simulator": recipe.get("simulator", simulator or "verilator")}
    args = BuildArgs.model_validate(recipe, strict=True)
    if args.simulator is None:
        raise ValueError("ut_native_build_recipe.simulator must name a supported simulator")
    if not args.source_file:
        raise ValueError("ut_native_build_recipe requires source_file")
    return args


def registered_build_options(cfg, args=None):
    """Project a configured recipe onto the semantic build receipt fields."""
    args = args if args is not None else registered_build(cfg)
    if args is None:
        return None
    return args.model_dump(exclude={"build_timeout", "jobs"})


class BuildToffeeDUT(UCTool):
    """Build the actual supplied DUT package with predictable, bounded Picker options."""

    name: str = "BuildToffeeDUT"
    budget_category: str = Field(default="execution", exclude=True)
    description: str = "Build supplied RTL using the selected Picker simulator. With an operator-registered recipe, call without arguments to build or reuse an output-bound matching package. Otherwise provide explicit RTL inputs and options. Refuses to replace existing packages."
    args_schema: type[BaseModel] = BuildArgs
    workspace: str
    project: str
    dut: str
    cfg: Any

    def _run(self, source_file=None, top=None, filelist=None, jobs=2, run_manager=None, simulator=None,
             timing=False, rtl_defines=None, include_dirs=None, build_timeout=None):
        """Validate arguments and native-output permissions before invoking Picker."""
        try:
            selected = self.cfg.get_value("runtime_options.ut_simulator", None)
            registered = registered_build(self.cfg)
            default = registered.simulator if registered else selected or "verilator"
            args = BuildArgs(source_file=source_file, top=top, simulator=default if simulator is None else simulator,
                              filelist=[] if filelist is None else filelist, jobs=jobs,
                              timing=timing, rtl_defines=[] if rtl_defines is None else rtl_defines,
                              include_dirs=[] if include_dirs is None else include_dirs, build_timeout=build_timeout)
            if registered is not None:
                if args != BuildArgs(simulator=default) and args != registered:
                    raise ValueError("Use BuildToffeeDUT() with the registered recipe; overrides are not allowed")
                args = registered
            if selected is not None and args.simulator != selected:
                raise ValueError(f"This task selected {selected}. Set ut_simulator before starting a different build.")
            if not args.source_file:
                raise ValueError("Provide source_file or configure ut_native_build_recipe")
            root = local_path(self.workspace, self.project, allow_root=True)
            if has_layout(root):
                check_layout(root)
            package = root / "dut" / self.dut
            if registered is not None and (package.exists() or package.is_symlink()):
                evidence = validate_package_receipts(self.workspace, project_layout(self.workspace, self.dut, self.project),
                                                     expected_options=registered_build_options(self.cfg, registered))
                return {"ok": True, "reused": True, "build_evidence": evidence}
            require_writable(self.workspace, self.cfg, [local_path(self.workspace, relative) for relative in
                              (f"{self.project}/dut/{self.dut}", f"{self.project}/results")], tree=True)
            timeout = self.cfg.get_value("runtime_options.ut_timeout", 1200) if args.build_timeout is None else args.build_timeout
            if args.build_timeout is not None and self.get_call_time_out() < timeout + 60:
                raise ValueError(f"Build budget {timeout}s needs a BuildToffeeDUT call window of at least {timeout + 60}s; "
                                 "ask the operator to grant that window, then retry without shortening the build budget")
            return build_dut(self.workspace, self.dut, self.project, args.source_file,
                             top=args.top, filelist=args.filelist, simulator=args.simulator, jobs=args.jobs, timing=args.timing,
                             rtl_defines=args.rtl_defines, include_dirs=args.include_dirs,
                              timeout=timeout,
                             cancelled=self.is_force_exit, progress=lambda message: self.stream_queue.put(message))
        except BuildInputError as error:
            return {"ok": False, **error.diagnostic}
        except (ValueError, OSError) as error:
            return {"ok": False, "error_code": "UT_BUILD_ERROR", "error": str(error),
                    "next_action": "Check source_file/filelist/include_dirs, timing, rtl_defines and build_timeout, then read guide_doc/ut_project.md. Preserve existing packages and failure logs; ask the operator for a sufficient call window or an unavailable toolchain."}

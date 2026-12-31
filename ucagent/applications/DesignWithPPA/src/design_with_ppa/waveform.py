"""Inspect a retained DesignWithPPA simulation capture through Toffee's decoder."""

from pathlib import Path
import re
from typing import Any

from pydantic import BaseModel, Field
from ucagent import UCTool

from .contracts import resolve_workspace_path
from .managed_testing import toffee_backend

# Direct imports also need the bundled application's import root before schema creation.
toffee_backend()
from toffee_ut.waveforms.query import WaveQuery, read_waveform_capture
from toffee_ut.waveforms.readers import configured_readers, reader_scope


class DesignWaveformArgs(WaveQuery):
    """Select the retained capture named in the exact RTL failure diagnostic."""

    waveform: str = Field(description="Workspace-relative path from rtl_debug.waveform.")


class InspectDesignWaveform(UCTool):
    """Read RTL debug traces without accessing private DUT members or restarting tests."""

    name: str = "InspectDesignWaveform"
    budget_category: str = Field(default="waveform", exclude=True)
    description: str = "Inspect rtl_debug.waveform from a targeted Check. Query the signal catalog, then specify signal_groups and an explicit begin_time/end_time window."
    args_schema: type[BaseModel] = DesignWaveformArgs
    workspace: str
    test_dir: str
    cfg: Any = None

    def _run(self, waveform, run_manager=None, **kwargs):
        """Restrict reads to direct, fixture-owned waveform paths in this test directory."""
        try:
            root = Path(self.workspace).resolve()
            data_dir = root / self.test_dir / "data"
            path = resolve_workspace_path(root, waveform, must_exist=True)
            if path != root / waveform or not path.is_relative_to(data_dir):
                raise ValueError("Select a retained waveform below the configured test directory")
            parts = path.relative_to(data_dir).parts
            if (len(parts) != 3 or re.fullmatch(r"toffee_tmp_[0-9a-f]{32}", parts[0]) is None
                    or re.fullmatch(r"[0-9a-f]{16}", parts[1]) is None or path.suffix not in {".vcd", ".fst"}):
                raise ValueError("Use the exact retained path reported by Check in rtl_debug.waveform")
            query = WaveQuery(**kwargs)
            with reader_scope(configured_readers(self.cfg)):
                return {"ok": True, "waveform": waveform, **read_waveform_capture(path, query)}
        except (ValueError, RuntimeError, OSError, ImportError) as error:
            return {"ok": False, "error": str(error)}

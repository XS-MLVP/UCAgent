"""The WaveInfo tool."""
from typing import Any

from pydantic import BaseModel, Field

from ucagent import UCTool

from ..simulation.pytest_runner import configured_seed
from ..simulation.waveform import Observations, WaveArgs, inspect_waveform
from ..waveforms.readers import WaveformUnavailable, configured_readers, reader_scope


class WaveInfo(UCTool):
    """Expose actual signal catalogs and run-bound waveform observations."""

    name: str = "WaveInfo"
    description: str = ("Inspect the recording of an exact executed node. Discover signals, locate candidate transitions "
                        "with events or cycle, or find joint levels with cycle_search. Then sample signal_groups "
                        "in [begin_time, end_time). Add at_time to reference this window and cursor in export_case. "
                        "Read-only; never runs tests or advances the DUT.")
    args_schema: type[BaseModel] = WaveArgs
    workspace: str
    project: str
    dut: str
    cfg: Any
    observations: Observations = Field(default_factory=Observations, exclude=True)

    def _run(self, test_case_name, run_manager=None, **kwargs):
        """Validate a read-only request and return a bounded result or actionable diagnostic."""
        try:
            args = WaveArgs(test_case_name=test_case_name, **kwargs)
            with reader_scope(configured_readers(self.cfg)):
                return inspect_waveform(self.workspace, self.project, self.dut, args,
                                        observations=self.observations, seed=configured_seed(self.cfg))
        except WaveformUnavailable:
            return {"ok": False, "error_code": "UT_WAVEFORM_UNAVAILABLE",
                    "error": "Waveform analysis is unavailable in the current tool runtime.",
                    "next_action": "Preserve the actual failure and ask the operator to repair the waveform tool before retrying WaveInfo."}
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as error:
            return {"ok": False, "error_code": "UT_WAVEFORM_INVALID", "error": str(error)[:1800],
                    "next_action": "Use the exact executed node and recorded waveform. Inspect the catalog, then request a bounded signal window using guide_doc/ut_waveform.md. Ask the operator if the waveform reader is unavailable."}

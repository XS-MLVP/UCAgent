"""The WaveInfo tool."""
from typing import Any

from pydantic import BaseModel

from ucagent import UCTool

from ..simulation.waveform import WaveArgs, _WaveformUnavailable, inspect_waveform


class WaveInfo(UCTool):
    """Expose actual signal catalogs and run-bound waveform observations."""

    name: str = "WaveInfo"
    description: str = "Inspect the waveform recorded for an exact executed DUT node, optionally from an exact archived run for current inputs. Omit signal_groups to discover signals. Supply relevant signal_groups and an explicit timestamp window to obtain run-bound evidence for Bug review. This tool never runs tests or advances the DUT."
    args_schema: type[BaseModel] = WaveArgs
    workspace: str
    project: str
    dut: str
    cfg: Any

    def _run(self, test_case_name, waveform=None, signal_query="**", signal_offset=0, signal_limit=100,
             signal_groups=None, begin_time=None, end_time=None, run_manager=None, run=None):
        """Validate a read-only request and return a bounded result or actionable diagnostic."""
        try:
            args = WaveArgs(test_case_name=test_case_name, waveform=waveform, signal_query=signal_query,
                            signal_offset=signal_offset, signal_limit=signal_limit, signal_groups=signal_groups,
                            begin_time=begin_time, end_time=end_time, run=run)
            return inspect_waveform(self.workspace, self.project, self.dut, args)
        except (_WaveformUnavailable, ImportError):
            return {"ok": False, "error_code": "UT_WAVEFORM_UNAVAILABLE",
                    "error": "Waveform analysis is unavailable in the current tool runtime.",
                    "next_action": "Preserve the actual failure and ask the operator to repair the waveform tool before retrying WaveInfo."}
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as error:
            return {"ok": False, "error_code": "UT_WAVEFORM_INVALID", "error": str(error)[:1800],
                    "next_action": "Use the exact executed node and recorded waveform. Inspect the catalog, then request a bounded signal window using guide_doc/ut_waveform.md. Ask the operator if the waveform reader is unavailable."}

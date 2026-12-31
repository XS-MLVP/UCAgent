"""Read-only comparison of two run-bound DUT recordings."""

from typing import Any

from pydantic import BaseModel

from ucagent import UCTool

from ..simulation.pytest_runner import configured_seed
from ..simulation.waveform import WaveDiffArgs, compare_waveforms
from ..waveforms.readers import WaveformUnavailable, configured_readers, reader_scope


class WaveDiff(UCTool):
    """Locate differing signal states at aligned clock edges."""

    name: str = "WaveDiff"
    description: str = ("Compare two recorded cases by aligned clock cycles. Return the first divergence, "
                        "nearby samples and differing cycles, or report unequal coverage of the requested range. "
                        "Check candidate differences with WaveInfo. Read-only.")
    args_schema: type[BaseModel] = WaveDiffArgs
    workspace: str
    project: str
    dut: str
    cfg: Any

    def _run(self, run_manager=None, **kwargs):
        """Compare selected recordings without running tests or generating evidence."""
        try:
            args = WaveDiffArgs(**kwargs)
            with reader_scope(configured_readers(self.cfg)):
                return compare_waveforms(self.workspace, self.project, self.dut, args, seed=configured_seed(self.cfg))
        except WaveformUnavailable:
            return {"ok": False, "error_code": "UT_WAVEFORM_UNAVAILABLE",
                    "error": "Waveform analysis is unavailable in the current tool runtime.",
                    "next_action": "Preserve the failure and ask the operator to repair waveform analysis before retrying WaveDiff."}
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as error:
            return {"ok": False, "error_code": "UT_WAVEFORM_INVALID", "error": str(error)[:1800],
                    "next_action": "Check both exact nodes, runs and signal widths with WaveInfo, then retry WaveDiff using guide_doc/ut_waveform.md."}

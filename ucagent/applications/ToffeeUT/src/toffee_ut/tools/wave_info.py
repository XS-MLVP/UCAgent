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
    budget_category: str = Field(default="waveform", exclude=True)
    description: str = ("Inspect the recording of an exact executed node. Discover signals, locate candidate transitions "
                        "with events or cycle, then sample signal_groups in [begin_time, end_time). Add at_time to "
                        "reference this signal window and cursor in export_case. Read-only; never runs tests or advances the DUT.")
    args_schema: type[BaseModel] = WaveArgs
    workspace: str
    project: str
    dut: str
    cfg: Any
    observations: Observations = Field(default_factory=Observations, exclude=True)

    def classify_budget_outcome(
        self,
        raw_args,
        result=None,
        *,
        error: BaseException | None = None,
        force_exit: bool = False,
    ) -> str:
        """Charge inventory calls and incomplete/error waveform queries as trial_error."""
        import json
        if error is not None or force_exit:
            return "trial_error"
        test_case = raw_args.get("test_case_name") if isinstance(raw_args, dict) else None
        if not isinstance(test_case, str) or not test_case.strip():
            return "trial_error"
        payload = result
        if hasattr(payload, "content") and hasattr(payload, "tool_call_id"):
            if getattr(payload, "status", None) == "error":
                return "trial_error"
            payload = payload.content
        if isinstance(payload, str):
            stripped = payload.strip()
            if stripped.startswith("[ERROR]"):
                return "trial_error"
            if stripped.startswith("{"):
                try:
                    payload = json.loads(stripped)
                except (TypeError, ValueError):
                    payload = None
        if isinstance(payload, dict):
            if payload.get("ok") is False:
                return "trial_error"
            if payload.get("status") in {"evidence_window_required", "error"}:
                return "trial_error"
            if payload.get("error_code") or payload.get("error"):
                return "trial_error"
        return super().classify_budget_outcome(
            raw_args, result, error=error, force_exit=force_exit
        )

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

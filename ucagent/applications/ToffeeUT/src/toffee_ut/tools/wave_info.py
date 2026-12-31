"""The WaveInfo tool."""
import json
from typing import Any

from pydantic import BaseModel, Field

from ucagent import UCTool

from ..workspace.paths import local_path, write_once
from ..workspace.write_permissions import require_writable
from ..simulation.pytest_runner import configured_seed
from ..simulation.waveform import Observations, WaveArgs, inspect_waveform
from ..waveforms.readers import WaveformUnavailable, configured_readers, reader_scope


class WaveInfo(UCTool):
    """Expose actual signal catalogs and run-bound waveform observations."""

    name: str = "WaveInfo"
    description: str = ("Inspect the recording of an exact executed node. Discover signals, locate candidate transitions "
                        "with events or cycle, or find joint levels with cycle_search. Then sample signal_groups "
                        "in [begin_time, end_time). Add at_time to reference this window and cursor in export_case. "
                        "Never runs or advances the DUT. Workflows may opt in to preserving a separate observation receipt for an explicit at_time.")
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
                result = inspect_waveform(self.workspace, self.project, self.dut, args,
                                        observations=self.observations, seed=configured_seed(self.cfg))
            if args.at_time is not None and self.cfg.get_value("runtime_options.ut_record_observations", False) is True:
                observation = self.observations.get(result["observation_id"])
                path = local_path(self.workspace, f"{self.project}/results/observations/{result['observation_id']}.json")
                require_writable(self.workspace, self.cfg, [path])
                path.parent.mkdir(parents=True, exist_ok=True)
                write_once(path, json.dumps(dict(run=observation.run, **observation.sample), sort_keys=True).encode())
                result["observation_receipt"] = path.relative_to(local_path(self.workspace, self.project)).as_posix()
            return result
        except WaveformUnavailable:
            return {"ok": False, "error_code": "UT_WAVEFORM_UNAVAILABLE",
                    "error": "Waveform analysis is unavailable in the current tool runtime.",
                    "next_action": "Preserve the actual failure and ask the operator to repair the waveform tool before retrying WaveInfo."}
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as error:
            return {"ok": False, "error_code": "UT_WAVEFORM_INVALID", "error": str(error)[:1800],
                    "next_action": "Use the exact executed node and recorded waveform. Inspect the catalog, then request a bounded signal window using guide_doc/ut_waveform.md. Ask the operator if the waveform reader is unavailable."}

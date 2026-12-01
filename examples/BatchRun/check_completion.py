"""Check the saved UCAgent task status before the batch advances."""

import argparse
import json
from pathlib import Path


def main() -> None:
    """Exit with an artifact-specific error unless the task completed and called Exit."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    status_path = parser.parse_args().workspace / ".ucagent/ucagent_info.json"
    try:
        status = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SystemExit(f"Cannot read task status from {status_path}: {error}") from None
    if not isinstance(status, dict):
        raise SystemExit(f"Invalid task status in {status_path}: expected a JSON object")
    if status.get("all_completed") is not True or status.get("is_agent_exit") is not True:
        raise SystemExit(f"Task did not complete and exit. Inspect {status_path} and the task logs.")


if __name__ == "__main__":
    main()

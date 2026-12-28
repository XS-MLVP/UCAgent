"""Fill analysis fields in .formal_records.yaml for TT/FA entries.

This script supports searching entries by ID (e.g., FA-001) or by 
property name (e.g., A_CK_ADD_RESULT). It also auto-initializes the 
analysis scaffold if run_results are present but analysis is missing.

Usage:
  python3 update_analysis.py -action show
  python3 update_analysis.py -type fa -id A_CK_ADD_RESULT -resolution RTL_BUG -analysis "..."
"""

import argparse
import os
import sys
from typing import Optional

# Bootstrap: Add UCAgent project root to sys.path
_root = os.path.dirname(os.path.abspath(__file__))
while _root != os.path.dirname(_root) and not os.path.exists(os.path.join(_root, "ucagent", "__init__.py")):
    _root = os.path.dirname(_root)
if _root not in sys.path:
    sys.path.insert(0, _root)

_skill_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _skill_root not in sys.path:
    sys.path.insert(0, _skill_root)

from lib.formal_paths import FormalPaths
from lib.formal_tools import get_file_hash, prepare_analysis, save_records, strip_prop_prefix
from lib.models import FormalRecords, AnalysisEntry
from ucagent.util.log import str_info

VALID_TT_ROOT_CAUSES = {"ASSUME_TOO_STRONG", "SIGNAL_CONSTANT", "WRAPPER_ERROR", "DESIGN_EXPECTED"}
VALID_TT_ACTIONS = {"FIXED", "ACCEPTED"}
VALID_FA_RESOLUTIONS = {"RTL_BUG", "ENV_FIXED", "ENV_PENDING", "COVER_EXPECTED_FAIL"}


def _find_target(records: FormalRecords, entry_type: str, search_id: str) -> Optional[AnalysisEntry]:
    if not records.analysis:
        return None
    
    entries = records.analysis.tt_entries if entry_type == "tt" else records.analysis.fa_entries
    
    # Strategy 1: Match by ID (exact)
    target = next((e for e in entries if e.id == search_id), None)
    if target:
        return target
        
    # Strategy 2: Match by property name (exact or normalized)
    search_norm = strip_prop_prefix(search_id)
    target = next((e for e in entries if e.prop_name == search_id or strip_prop_prefix(e.prop_name) == search_norm), None)
    
    return target


def _fill(records: FormalRecords, args):
    target = _find_target(records, args.entry_type, args.id)
    if not target:
        raise ValueError(f"{args.entry_type.upper()} entry '{args.id}' not found. Check ID or property name.")

    updated = []
    if args.root_cause:
        if args.root_cause.upper() not in VALID_TT_ROOT_CAUSES:
            raise ValueError(f"Invalid root_cause '{args.root_cause}'. Valid: {VALID_TT_ROOT_CAUSES}")
        target.root_cause = args.root_cause.upper()
        updated.append("root_cause")
        
    if args.related_assume:
        target.related_assume = args.related_assume
        updated.append("related_assume")
        
    if args.analysis:
        target.analysis = args.analysis
        updated.append("analysis")
        
    if args.action_val:
        if args.action_val.upper() not in VALID_TT_ACTIONS:
            raise ValueError(f"Invalid action '{args.action_val}'. Valid: {VALID_TT_ACTIONS}")
        target.action = args.action_val.upper()
        updated.append("action")
        
    if args.action_detail:
        target.action_detail = args.action_detail
        updated.append("action_detail")
        
    if args.resolution:
        if args.resolution.upper() not in VALID_FA_RESOLUTIONS:
            raise ValueError(f"Invalid resolution '{args.resolution}'. Valid: {VALID_FA_RESOLUTIONS}")
        target.resolution = args.resolution.upper()
        updated.append("resolution")

    if not updated:
        raise ValueError("No fields provided to update")
    return str_info(f"✅ Updated {target.id} ({target.prop_name}): {', '.join(updated)}")


def _show(records: FormalRecords):
    tt = records.analysis.tt_entries
    fa = records.analysis.fa_entries
    lines = ["📋 Current analysis:"]
    if tt:
        lines.append(f"\n  TRIVIALLY_TRUE ({len(tt)}):")
        for e in tt:
            filled = "✅" if e.root_cause != "[LLM-TODO]" and e.root_cause else "❌"
            lines.append(f"    {filled} {e.id}: {e.prop_name} → {e.root_cause or '?'}")
    if fa:
        lines.append(f"\n  FALSE ({len(fa)}):")
        for e in fa:
            filled = "✅" if e.resolution != "[LLM-TODO]" and e.resolution else "❌"
            lines.append(f"    {filled} {e.id}: {e.prop_name} → {e.resolution or '?'}")
            
    if not tt and not fa:
        lines.append("  (No abnormal properties detected)")
        
    return str_info("\n".join(lines))


def main():
    parser = argparse.ArgumentParser(description="Update formal environment analysis")
    parser.add_argument("-action", choices=["fill", "show"], default="fill")
    parser.add_argument("-type", choices=["tt", "fa"], default="tt", dest="entry_type")
    parser.add_argument("-id", default="", help="Entry ID (e.g. FA-001) or Property Name")
    parser.add_argument("-root_cause", default="", help="TT root cause")
    parser.add_argument("-related_assume", default="", help="Related assume")
    parser.add_argument("-analysis", default="", help="Analysis process details")
    parser.add_argument("-action_val", default="", help="TT action: FIXED/ACCEPTED")
    parser.add_argument("-action_detail", default="", help="Action detail")
    parser.add_argument("-resolution", default="", help="FA resolution: RTL_BUG/ENV_FIXED/etc.")
    args = parser.parse_args()

    if args.action == "fill" and not args.id:
        parser.error("Missing -id (ID or Property Name required)")
    try:
        paths = FormalPaths()
        before = get_file_hash(paths.records_yaml)
        records, changed = prepare_analysis(paths)
        result = _show(records) if args.action == "show" else _fill(records, args)
        if changed or args.action == "fill":
            save_records(paths.records_yaml, records, expected_hash=before)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(result)


if __name__ == "__main__":
    main()

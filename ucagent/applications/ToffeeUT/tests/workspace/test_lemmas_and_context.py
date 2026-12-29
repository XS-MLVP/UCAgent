"""Tests for built-in and optional constraint lemmas in the UT workflow."""

from importlib import metadata
import json
from pathlib import Path

import pytest

from toffee_ut.lemmas import (
    BUILTIN_PACK_ID,
    ENTRY_POINT_GROUP,
    build_lemma_hint,
    load_selected_lemmas,
    render_lemma_card,
    render_lemma_index,
    validate_lemma_disposition,
)
from toffee_ut.tools.ut_project import UTProject
from toffee_ut.workspace.specifications import validate_design_extensions, validate_lemma_dispositions


def _write_fake_pack(base: Path, pack_id: str, lemma_id: str, hints: list[str] | None = None) -> Path:
    pack_dir = base / pack_id
    pack_dir.mkdir(parents=True)
    (pack_dir / "manifest.yaml").write_text(
        f"pack_id: {pack_id}\n"
        f"version: '0.1.0'\n"
        f"tier: 1\n"
        f"kind: domain\n"
        f"title: Fake {pack_id}\n"
        f"lemmas_file: lemmas.yaml\n"
        f"auto_match_hints: {json.dumps(hints or [])}\n",
        encoding="utf-8",
    )
    (pack_dir / "lemmas.yaml").write_text(
        "lemmas:\n"
        f"  - id: {lemma_id}\n"
        f"    pack: {pack_id}\n"
        "    version: '0.1.0'\n"
        "    title: Sample constraint\n"
        "    applies_when: ['has sample interface']\n"
        "    statement: 'Output must remain valid while stalled without abort.'\n"
        "    exceptions_and_waivers: ['Explicit protocol waiver documented upstream.']\n"
        "    trigger_recipe: 'Drive valid=1, hold ready=0 for 2 cycles, inspect outputs.'\n"
        "    observation_points: 'valid, ready, bits'\n"
        "    source_ref: 'unit test'\n"
        "    bug_report_template: 'Violates {id} ({pack}@{version}) at {cycle}.'\n",
        encoding="utf-8",
    )
    return pack_dir


def test_builtin_tier0_pack_is_compact_and_domain_agnostic():
    loaded, available = load_selected_lemmas([])
    assert [p.manifest.pack_id for p in loaded] == [BUILTIN_PACK_ID]
    assert BUILTIN_PACK_ID in available
    tier0 = loaded[0]
    assert tier0.manifest.tier == 0
    assert len(tier0.lemmas) == 21
    assert all(card.best_layer in {"ut", "formal", "it", "system", "static"} for card in tier0.lemmas)
    index = render_lemma_index(loaded)
    assert len(index) < 3800
    assert "| Layer |" in index
    for card in tier0.lemmas:
        assert "CACHE" not in card.id and "AXI" not in card.id
        rendered = render_lemma_card(card)
        assert card.id in rendered and "Bug report template" in rendered


def test_plugin_entry_point_discovery_and_no_override(tmp_path, monkeypatch):
    pack_dir = _write_fake_pack(tmp_path, "demo", "L-DEMO-CHECK-01", hints=["demoSig"])

    class FakeEP:
        name = "demo"
        group = ENTRY_POINT_GROUP

        def load(self):
            return lambda: pack_dir

    monkeypatch.setattr(metadata, "entry_points", lambda group=None: [FakeEP()] if group == ENTRY_POINT_GROUP else [])
    hint, loaded, suggestions = build_lemma_hint([], auto_hint=True, signal_text="input io_demoSig_valid;")
    assert [p.manifest.pack_id for p in loaded] == [BUILTIN_PACK_ID]
    assert suggestions == [("demo", ["demoSig"])]
    assert "demo" in hint and "不自动加载" in hint

    loaded_sel, _ = load_selected_lemmas(["demo"])
    assert [p.manifest.pack_id for p in loaded_sel] == [BUILTIN_PACK_ID, "demo"]

    override_dir = _write_fake_pack(tmp_path, BUILTIN_PACK_ID, "L-CORE-FAKE-01")

    class BadEP:
        name = "override"
        group = ENTRY_POINT_GROUP

        def load(self):
            return lambda: override_dir

    monkeypatch.setattr(metadata, "entry_points", lambda group=None: [BadEP()] if group == ENTRY_POINT_GROUP else [])
    # Discovery no longer imports an unselected provider, even one with a bad manifest.
    assert load_selected_lemmas([])[0][0].source == 'builtin'
    with pytest.raises(ValueError, match="may not override built-in"):
        load_selected_lemmas(['override'])


def test_unknown_pack_and_duplicate_id_rejected(tmp_path):
    with pytest.raises(ValueError, match="Unknown lemma pack"):
        load_selected_lemmas(["nonexistent"])
    dup_dir = _write_fake_pack(tmp_path, "dup", "L-HS-HOLD-01")
    with pytest.raises(ValueError, match="Duplicate lemma id"):
        load_selected_lemmas(["dup"], extra_paths=[dup_dir])


@pytest.mark.parametrize("entry,expect_ok", [
    ({"id": "L-HS-HOLD-01", "status": "APPLIES"}, True),
    ({"id": "L-HS-HOLD-01", "status": "WAIVED", "evidence": ""}, False),
    ({"id": "L-HS-HOLD-01", "status": "WAIVED", "evidence": "当前 RTL 如此"}, False),
    ({"id": "L-HS-HOLD-01", "status": "WAIVED", "evidence": "matches current RTL behavior"}, False),
    ({"id": "L-HS-HOLD-01", "status": "WAIVED", "evidence": "as implemented in SampleUnit.sv"}, False),
    ({"id": "L-HS-HOLD-01", "status": "WAIVED", "evidence": "上游 UpstreamArb.scala:128 保证禁止相邻拍同组发射请求"}, True),
    ({"id": "L-HS-HOLD-01", "status": "NOT_APPLICABLE", "evidence": "纯组合模块，无 valid/ready 握手口"}, True),
    ({"id": "L-HS-HOLD-01", "status": "NOT_APPLICABLE", "evidence": ""}, False),
])
def test_validate_lemma_disposition_blocks_rtl_self_waiver(entry, expect_ok):
    errors = validate_lemma_disposition(entry)
    assert (not errors) is expect_ok, errors


class _FakeCfg:
    def __init__(self, values: dict):
        self._values = values

    def get_value(self, key: str, default=None):
        return self._values.get(key, default)


def test_ut_project_lemmas_tool_progressive_disclosure(tmp_path):
    rtl = tmp_path / "rtl/DemoUnit.sv"
    rtl.parent.mkdir(parents=True)
    rtl.write_text("module DemoUnit(input clock, input reset, input io_demoSig_valid);\nendmodule\n", encoding="utf-8")
    pack_dir = _write_fake_pack(tmp_path, "demo", "L-DEMO-CHECK-01", hints=[r"(?:^|[^A-Za-z])demoSig(?:[^A-Za-z]|$)"])
    cfg = _FakeCfg({
        "runtime_options.ut_lemma_packs": [],
        "runtime_options.ut_lemma_pack_paths": [str(pack_dir)],
        "runtime_options.ut_lemma_auto_hint": True,
        "runtime_options.ut_rtl_dirs": ["rtl"],
    })
    tool = UTProject(workspace=str(tmp_path), project="ut_project", dut="DemoUnit", cfg=cfg)

    idx = tool._run(action="lemmas")
    assert idx["ok"] is True
    assert idx["loaded_packs"] == ["core-rtl@0.1.0"]
    assert "L-HS-HOLD-01" in idx["lemma_ids"]
    assert idx["suggestions"] == [{"pack_id": "demo", "matched": [r"(?:^|[^A-Za-z])demoSig(?:[^A-Za-z]|$)"]}]

    expanded = tool._run(action="lemmas", lemma_ids=["L-HS-HOLD-01", "L-HS-HOLD-01"])
    assert expanded["ok"] is True
    assert len(expanded["cards"]) == 1
    assert "Bug report template" in expanded["cards"][0]["markdown"]
    assert "Trigger recipe" in expanded["cards"][0]["markdown"]

    missing_unloaded = tool._run(action="lemmas", lemma_ids=["L-DEMO-CHECK-01"])
    assert missing_unloaded["ok"] is False
    assert missing_unloaded["error_code"] == "UT_LEMMA_NOT_FOUND"
    assert 'demo' in missing_unloaded['unloaded_packs']
    assert 'ut_lemma_packs' in missing_unloaded['next_action']

    wrong_action = tool._run(action="inspect", lemma_ids=["L-HS-HOLD-01"])
    assert wrong_action["ok"] is False
    assert "only for action=lemmas" in wrong_action["error"]

    filtered_cfg = _FakeCfg({
        "runtime_options.ut_lemma_packs": [],
        "runtime_options.ut_lemma_pack_paths": [str(pack_dir)],
        "runtime_options.ut_lemma_auto_hint": False,
        "runtime_options.ut_lemma_layers": ["ut", "formal"],
    })
    filtered_tool = UTProject(workspace=str(tmp_path), project="ut_project", dut="DemoUnit", cfg=filtered_cfg)
    fidx = filtered_tool._run(action="lemmas")
    assert fidx["ok"] is True
    assert fidx["layers_filter"] == ["ut", "formal"]
    assert fidx["deferred_count"] == 6
    assert "L-CDC-SYNC-01" not in fidx["lemma_ids"]
    # Deferred lemmas remain expandable if explicitly requested.
    deferred_card = filtered_tool._run(action="lemmas", lemma_ids=["L-CDC-SYNC-01"])
    assert deferred_card["ok"] is True
    assert "L-CDC-SYNC-01" in deferred_card["cards"][0]["markdown"]


def test_ut_project_lemmas_queries_installed_package_skills(tmp_path, monkeypatch):
    from toffee_ut.lemmas import SKILL_ENTRY_POINT_GROUP

    skills_root = tmp_path / "pkg_skills"
    sdir = skills_root / "uca-lemma-soc"
    sdir.mkdir(parents=True)
    (sdir / "SKILL.md").write_text(
        "---\nname: uca-lemma-soc\ndescription: Demo skill.\n---\n\n# Demo Title\n\n## Usage\nUse pack.\n",
        encoding="utf-8",
    )

    class FakeSkillEP:
        name = "uca-lemma-soc"
        group = SKILL_ENTRY_POINT_GROUP

        def load(self):
            return lambda: skills_root

    monkeypatch.setattr(metadata, "entry_points", lambda group=None: [FakeSkillEP()] if group == SKILL_ENTRY_POINT_GROUP else [])
    cfg = _FakeCfg({"runtime_options.ut_lemma_packs": [], "runtime_options.ut_lemma_auto_hint": False})
    tool = UTProject(workspace=str(tmp_path), project="ut_project", dut="DemoUnit", cfg=cfg)

    idx = tool._run(action="lemmas")
    assert idx["ok"] is True
    assert idx["available_skills"] == ["uca-lemma-soc"]

    full = tool._run(action="lemmas", skill="uca-lemma-soc")
    assert full["ok"] is True
    assert full["skill"] == "uca-lemma-soc"
    assert "Use pack." in full["content"]
    assert full["sections"] == {"1": "Demo Title", "2": "Usage"}

    sec = tool._run(action="lemmas", skill="uca-lemma-soc", section="2")
    assert sec["ok"] is True and sec["section"] == "Usage" and "Use pack." in sec["content"]

    missing = tool._run(action="lemmas", skill="nonexistent-skill")
    assert missing["ok"] is False and missing["error_code"] == "UT_LEMMA_SKILL_NOT_FOUND"

    both = tool._run(action="lemmas", lemma_ids=["L-HS-HOLD-01"], skill="uca-lemma-soc")
    assert both["ok"] is False and "not both" in both["error"]


def test_validate_design_extensions_lemma_dispositions_backward_compatible():
    # Legacy specs without lemma_dispositions continue to pass untouched.
    assert validate_lemma_dispositions({"requirements": []}) is None
    validate_design_extensions({}, set())

    valid_ids = frozenset({"L-HS-HOLD-01", "L-RST-CLEAN-01"})
    good = {
        'dut': 'Demo',
        "lemma_dispositions": [
            {"id": "L-HS-HOLD-01", "status": "WAIVED", "evidence": "Upstream spec §4.2 guarantees abort before stall release"},
            {'id': 'L-RST-CLEAN-01', 'status': 'APPLIES', 'targets': ['Demo'], 'evidence': 'Reset clears in-flight work'},
        ]
    }
    assert validate_design_extensions(good, set(), valid_lemma_ids=valid_ids) is None
    assert validate_lemma_dispositions(good, valid_lemma_ids=valid_ids) == {
        "APPLIES": 1, "WAIVED": 1, "NOT_APPLICABLE": 0,
    }

    # Self-justified WAIVED must be rejected.
    bad_self = {"lemma_dispositions": [{"id": "L-HS-HOLD-01", "status": "WAIVED", "evidence": "RTL代码就是这样的"}]}
    with pytest.raises(ValueError, match="self-justify"):
        validate_design_extensions(bad_self, set(), valid_lemma_ids=valid_ids)

    # Unknown / unloaded lemma ID must be rejected when valid_lemma_ids is provided.
    bad_unknown = {"lemma_dispositions": [{"id": "L-CACHE-INVALID-FIRST-01", "status": "APPLIES"}]}
    with pytest.raises(ValueError, match="未加载或未知引理"):
        validate_design_extensions(bad_unknown, set(), valid_lemma_ids=valid_ids)

    # Duplicate lemma IDs must be rejected.
    bad_dup = {
        'dut': 'Demo',
        "lemma_dispositions": [
            {'id': 'L-HS-HOLD-01', 'status': 'APPLIES', 'targets': ['Demo'], 'evidence': 'Stalled valid must persist'},
            {"id": "L-HS-HOLD-01", "status": "NOT_APPLICABLE", "evidence": "no ready port"},
        ]
    }
    with pytest.raises(ValueError, match="重复引理编号"):
        validate_design_extensions(bad_dup, set(), valid_lemma_ids=valid_ids)


def test_stage_check_context_validates_lemma_dispositions(tmp_path):
    from toffee_ut.checkers.project_audit import StageCheckContext
    from toffee_ut.checkers.rules import specification as spec_rules

    design = {
        'dut': 'Demo',
        "behavior_groups": [{
            "id": "FG-1", "behavior": "basic", "source": "README.md",
            "responsibility": "DUT", "requirements": ["FC-1"],
        }],
        "lemma_dispositions": [
            {'id': 'L-HS-HOLD-01', 'status': 'APPLIES', 'targets': ['Demo'], 'evidence': 'Stalled valid must persist'},
            {"id": "L-RST-CLEAN-01", "status": "NOT_APPLICABLE", "evidence": "pure combinational block"},
        ],
    }
    ctx = StageCheckContext(
        workspace=str(tmp_path), project="ut_project", dut="Demo", phase="points",
        lemma_packs=(), lemma_pack_paths=None,
    )
    # Seed cached properties without staging files on disk.
    ctx.__dict__["design"] = design
    ctx.__dict__["requirements"] = {"FC-1": {"id": "FC-1"}}
    res = spec_rules.points(ctx)
    assert res["ok"] is True
    assert res["lemma_dispositions"] == {"APPLIES": 1, "WAIVED": 0, "NOT_APPLICABLE": 1}

    bad_ctx = StageCheckContext(
        workspace=str(tmp_path), project="ut_project", dut="Demo", phase="points",
        lemma_packs=(), lemma_pack_paths=None,
    )
    bad_ctx.__dict__["design"] = {
        **design,
        "lemma_dispositions": [{"id": "L-HS-HOLD-01", "status": "WAIVED", "evidence": "matches current RTL"}],
    }
    bad_ctx.__dict__["requirements"] = {"FC-1": {"id": "FC-1"}}
    with pytest.raises(ValueError, match="self-justify"):
        spec_rules.points(bad_ctx)


def test_unselected_broken_provider_does_not_block_lookup_or_scan_cards(tmp_path, monkeypatch):
    """A missing optional payload must affect only a task selecting that provider."""
    root = _write_fake_pack(tmp_path, 'partial', 'L-PARTIAL-01', hints=['Sample'])
    (root / 'lemmas.yaml').unlink()
    calls = []

    class Partial:
        """Expose metadata for an incompletely installed optional package."""
        name = 'partial'

        def load(self):
            """Record provider resolution independently of the broken card payload."""
            calls.append(self.name)
            return root

    monkeypatch.setattr(metadata, 'entry_points', lambda group: [Partial()] if group == ENTRY_POINT_GROUP else [])
    tool = UTProject(workspace=str(tmp_path), project='ut_project', dut='Sample', cfg=_FakeCfg({}))
    assert tool._run(action='lemmas', lemma_ids=['L-HS-HOLD-01'])['ok']
    assert tool._run(action='lemmas', lemma_ids=['L-NOT-FOUND'])['unloaded_packs'] == ['partial']
    build_lemma_hint([], auto_hint=False)
    assert not calls
    assert tool._run(action='lemmas')['suggestions'][0]['pack_id'] == 'partial'
    with pytest.raises(ValueError, match='partial.*lemmas_file'):
        load_selected_lemmas(['partial'])


def test_local_pack_refreshes_both_files_and_preserves_task_isolation(tmp_path, monkeypatch):
    """Cached metadata/cards must track edits and cannot confer a selection on the next task."""
    root = _write_fake_pack(tmp_path, 'local', 'L-LOCAL-01')
    files = []
    original = Path.read_text

    def track(path, *args, **kwargs):
        """Observe disk reads of the local YAML pair only."""
        if path.parent == root:
            files.append(path.name)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'read_text', track)
    for _ in range(2):
        assert load_selected_lemmas(['local'], extra_paths=[root])[0][1].lemmas[0].id == 'L-LOCAL-01'
    assert files == ['manifest.yaml', 'lemmas.yaml']
    assert 'local' not in load_selected_lemmas([])[1]
    cards = root / 'lemmas.yaml'
    cards.write_text(original(cards).replace('L-LOCAL-01', 'L-LOCAL-02'))
    assert load_selected_lemmas(['local'], extra_paths=[root])[0][1].lemmas[0].id == 'L-LOCAL-02'
    manifest = root / 'manifest.yaml'
    manifest.write_text(original(manifest).replace('Fake local', 'Updated local'))
    assert load_selected_lemmas(['local'], extra_paths=[root])[0][1].manifest.title == 'Updated local'


@pytest.mark.parametrize('skills', [False, True])
def test_candidates_and_coverage_recheck_use_discovered_rtl_and_current_profile(tmp_path, skills):
    """A shortlist is never an exclusion, even when the initial layer filter hides static cards."""
    from ucagent.core.tools.uctool import to_mcp_tool

    folder = tmp_path / 'Demo/rtl'
    folder.mkdir(parents=True)
    (folder / 'Demo.v').write_text('module Demo(input clk, input fifoPush, input fpu_valid); // error\n'
                                  'always_comb case (clk) default: first = 1; endcase endmodule\n')
    pack = _write_fake_pack(tmp_path, 'extra', 'L-EXTRA-CHECK', hints=['fpu_valid'])
    cfg = _FakeCfg({'runtime_options.ut_lemma_pack_paths':[str(pack)], 'skill.use_skill':skills,
                    'runtime_options.ut_lemma_layers':['ut', 'formal']})
    tool = UTProject(workspace=str(tmp_path), project='ut_project', dut='Demo', cfg=cfg)
    assert 'lemma_view' in to_mcp_tool(tool).parameters['properties']
    shortlist = tool._run(action='lemmas', lemma_view='candidates')
    assert 'L-QUEUE-CONS-01' in shortlist['lemma_ids'] and 'L-ISO-KILL-01' not in shortlist['lemma_ids']
    assert not {'L-ERR-STICKY-01', 'L-RST-CLEAN-01', 'L-ISO-DISABLE-01'}.intersection(shortlist['lemma_ids'])
    assert any(s['pack_id'] == 'extra' for s in shortlist['suggestions'])
    assert 'L-FSM-SAFE-RECOV-01' not in shortlist['lemma_ids']
    design = tmp_path / 'ut_project/docs/spec/design/Demo.md'
    design.parent.mkdir(parents=True)
    design.write_text('```yaml\nkind: design\ndut: Demo\nprofile: {flush_redirect: true}\n```\n')
    assert 'L-ISO-KILL-01' in tool._run(action='lemmas', lemma_view='candidates')['lemma_ids']
    full = tool._run(action='lemmas', lemma_view='all')
    assert len(full['lemma_ids']) == 21 and 'L-FSM-SAFE-RECOV-01' in full['lemma_ids']
    assert 'L-EXTRA-CHECK' not in full['lemma_ids']
    assert not tool._run(action='inspect', lemma_view='all')['ok']
    assert not tool._run(action='lemmas', lemma_view='all', lemma_ids=['L-ISO-KILL-01'])['ok']


def test_four_state_shortlist_uses_control_outputs_and_state_profile():
    """Control-state leakage needs review even without a ready/valid interface or an explicit X literal."""
    card = 'L-RTL-XPROP-CTRL-01'
    assert card in build_lemma_hint([], signal_text='output wire tx_busy;', auto_hint=False)[0]
    assert card in build_lemma_hint([], signal_text='Block', profile={'stateful': True}, auto_hint=False)[0]
    assert card not in build_lemma_hint([], signal_text='Block', profile={'stateful': False}, auto_hint=False)[0]

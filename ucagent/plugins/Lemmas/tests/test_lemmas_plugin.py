"""Tests for the bundled Lemmas capability plugin (kind='plugin', workflows=())."""

from importlib import metadata
from pathlib import Path

from ucagent.core.plugins import (
    PluginContext,
    available_plugin_names,
    collect_plugin_resources,
    create_plugin_tools,
    load_plugin,
)


def test_lemmas_is_discovered_as_bundled_capability_plugin_not_application():
    names = available_plugin_names(include_bundled=True)
    assert "lemmas" in names
    loaded = load_plugin("lemmas", check_dependencies=False)
    assert loaded.plugin.name == "lemmas"
    assert loaded.plugin.kind == "plugin"
    assert loaded.plugin.workflows == ()
    assert loaded.plugin.skill_entry_point_groups == ("ucagent.skill_packages",)


def test_lemmas_plugin_tool_and_skill_entry_points(tmp_path, monkeypatch):
    loaded = load_plugin("lemmas", check_dependencies=False)
    skills_root = tmp_path / "ext_skills"
    sdir = skills_root / "uca-lemma-soc"
    sdir.mkdir(parents=True)
    (sdir / "SKILL.md").write_text(
        "---\nname: uca-lemma-soc\ndescription: External SoC lemma skill.\n---\n\n# Overview\n\n## Layers\nUse ut+formal.\n",
        encoding="utf-8",
    )

    class FakeEP:
        name = "uca-lemma-soc"
        group = "ucagent.skill_packages"

        def load(self):
            return lambda: skills_root

    monkeypatch.setattr(metadata, "entry_points", lambda group=None: [FakeEP()] if group == "ucagent.skill_packages" else [])

    # Active capability plugin mounts external skills even without a workflow-level declaration.
    _, skills = collect_plugin_resources([loaded])
    assert skills == [("lemmas", skills_root)]

    # Shared QueryLemmas tool works in any workflow context.
    ctx = PluginContext(
        workspace=tmp_path, output_dir="out", write_dirs=("out",),
        un_write_dirs=(), cfg=None, plugin_root=loaded.plugin.root, dut_name="DemoDut",
    )
    tools = create_plugin_tools([loaded], ctx)
    assert [t.name for t in tools] == ["QueryLemmas"]
    qtool = tools[0]

    idx = qtool._run(layers=["ut", "formal"])
    assert idx["ok"] is True
    assert idx["loaded_packs"] == ["core-rtl@0.1.0"]
    assert idx["available_skills"] == ["uca-lemma-soc"]
    assert idx["deferred_count"] == 6

    card = qtool._run(lemma_ids=["L-HS-HOLD-01"])
    assert card["ok"] is True and card["cards"][0]["id"] == "L-HS-HOLD-01"

    sk = qtool._run(skill="uca-lemma-soc", section="2")
    assert sk["ok"] is True and sk["section"] == "Layers" and "Use ut+formal." in sk["content"]

"""Tests for the bundled Lemmas capability plugin (kind='plugin', workflows=())."""

from importlib import metadata
from pathlib import Path
import shutil
import subprocess

import pytest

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
    assert not qtool._run(layers=['formla'])['ok']
    assert 'L-FSM-SAFE-RECOV-01' in qtool._run(layers=['static'])['lemma_ids']

    card = qtool._run(lemma_ids=["L-HS-HOLD-01"])
    assert card["ok"] is True and card["cards"][0]["id"] == "L-HS-HOLD-01"

    sk = qtool._run(skill="uca-lemma-soc", section="2")
    assert sk["ok"] is True and sk["section"] == "Layers" and "Use ut+formal." in sk["content"]


@pytest.mark.skipif(not shutil.which('verilator'), reason='requires Verilator with timed assertion support')
def test_formal_hints_check_the_right_sample_and_abort_window(tmp_path):
    """Exercise the actual card expressions on legal stalls, cancellation and deliberate violations."""
    load_plugin('lemmas', check_dependencies=False)
    from ucagent_lemmas import load_selected_lemmas

    hints = {c.id: c.formal_hint.strip() for c in load_selected_lemmas([])[0][0].lemmas if c.formal_hint}
    source = tmp_path / 'probe.sv'
    source.write_text(f'''module probe;
  bit clk, reset, abort, valid, ready, enable, gated_out_valid;
  bit contract_hold_drain_or_abort = 1, resume_as_specified = 1, stale_revived_on_reenable;
  bit [7:0] bits, gated_state;
  task automatic tick; #5; clk=1; #5; clk=0; endtask
  assert property (@(posedge clk) {hints['L-HS-HOLD-01']}) else $display("HOLD %0t", $time);
  assert property (@(posedge clk) {hints['L-ISO-DISABLE-01']}) else $display("GATE %0t", $time);
  assert property (@(posedge clk) {hints['L-ISO-ENABLE-TRAN-01']}) else $display("EDGE %0t", $time);
  initial begin
    reset=1; tick();
    reset=0; valid=1; enable=1; tick();
    // Previous enabled edge can change state. Abort cancels the outstanding hold.
    abort=1; valid=0; enable=0; gated_state=1; tick();
    abort=0; valid=1; enable=1; tick();
    reset=1; valid=0; tick();
    reset=0; valid=1; enable=0; tick();
    // State advanced illegally during disable; re-enable must not mask it. Payload changed while stalled.
    gated_state=2; enable=1; stale_revived_on_reenable=1; bits=1; ready=1; tick();
    enable=0; contract_hold_drain_or_abort=0; gated_out_valid=1; tick();
    gated_out_valid=0; tick();
    $finish;
  end
endmodule\n''')
    subprocess.run(['verilator', '--binary', '--timing', '--assert', '--top', 'probe', 'probe.sv'],
                   cwd=tmp_path, check=True, timeout=120)
    output = subprocess.check_output([tmp_path / 'obj_dir/Vprobe'], text=True, timeout=15)
    assert sorted(line for line in output.splitlines() if line.startswith(('GATE ', 'HOLD ', 'EDGE '))) == [
        'EDGE 65', 'EDGE 75', 'GATE 65', 'GATE 75', 'HOLD 65']

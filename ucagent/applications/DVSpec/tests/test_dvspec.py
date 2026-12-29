"""Exercise the bundled reference without loading a design or verification application."""

import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from ucagent import PluginContext, to_mcp_tool
from ucagent.core.plugins import create_plugin_tools, load_plugin
from ucagent.util.markdown import markdown_heading_spacing_errors

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "src/dvspec/spec"
README = ROOT / "README.md"
INTEGRATION = ROOT / "docs/integration.md"
API = ROOT / "docs/api.md"
GUIDES = (README, INTEGRATION, API)


def test_dvspec_assets_and_reader(tmp_path):
    loaded = load_plugin("dvspec")
    plugin = loaded.plugin
    assert plugin.kind == "plugin" and not plugin.workflows
    assert plugin.root == ROOT
    assert set(plugin.assets) == {*GUIDES, SPEC}
    for document in GUIDES:
        assert str(document) in plugin.launch_hooks.cli_help()
    context = PluginContext(tmp_path, "output", (), (), None, plugin.root)
    reader, = create_plugin_tools([loaded], context)
    assert reader.name == "ReadDVSpec"
    schema = to_mcp_tool(reader).parameters
    documents = schema["properties"]["document"]["enum"]
    reference = API.read_text(encoding="utf-8")
    for name in (reader.name, *documents, *(checker.__name__ for checker in plugin.checkers)):
        assert f"`{name}`" in reference, name
    assert {"Design", "Verification", "Model", "Traceability", "Extensions"} <= set(documents)
    overview = reader.invoke({})
    assert overview == reader.invoke({"document": "handbook"})
    assert overview["path"] == "README.md" and "DVSpec" in overview["content"]
    for document in documents:
        excerpt = reader.invoke({"document": document, "count": 3})
        source = plugin.root / excerpt["path"]
        assert source == README or source.resolve().is_relative_to(SPEC)
        assert excerpt["content"] == "\n".join(source.read_text().splitlines()[:3])
        assert excerpt["next_start"] == 4
        last = reader.invoke({"document": document, "start": excerpt["total"]})
        assert last["next_start"] is None
    assert not list(tmp_path.iterdir())
    assert reader.invoke({"start": 99999})["next_action"]
    for args in ({"document": "../setting.yaml"}, {"start": 0}, {"count": 101}):
        with pytest.raises(ValidationError):
            reader.args_schema.model_validate(args)


def test_dvspec_is_a_self_contained_reference():
    for section in ("Design", "Verification", "Model", "Traceability", "Extensions"):
        assert f"(src/dvspec/spec/{section}/README.md)" in README.read_text()
    assert "(docs/integration.md)" in README.read_text()
    assert "(docs/api.md)" in README.read_text()
    for document in (*GUIDES, *SPEC.rglob("*.md")):
        body = document.read_text()
        assert not markdown_heading_spacing_errors(body), document
        assert not re.search(r"\ufffd|\.svg\b|<svg\b", body, re.IGNORECASE), document
        for link in re.findall(r"\]\(([^)]+)\)", body):
            path, _, anchor = link.partition("#")
            target = (document.parent / path).resolve() if path else document
            assert target in GUIDES or target.is_relative_to(SPEC), (document, link)
            assert target.is_file(), (document, link)
            if not anchor:
                continue
            lines = re.fullmatch(r"L(\d+)(?:-L(\d+))?", anchor)
            if lines:
                start, end = lines.groups()
                assert 1 <= int(start) <= int(end or start) <= len(target.read_text().splitlines()), link
            elif target == SPEC / 'Design/design_document_zh.md':
                headings = re.findall(r'^#+ (.+)$', target.read_text(), re.MULTILINE)
                assert [re.sub(r'[^\w-]', '', title) for title in headings].count(anchor) == 1, link
            else:
                assert target.read_text().count(f'<a id="{anchor}"></a>') == 1, (document, link)


def test_plan_diagrams_use_scoped_labels_and_feature_levels():
    overview = README.read_text()
    verification = (SPEC / "Verification/README.md").read_text()
    assert "(src/dvspec/spec/Verification/README.md#plan-views)" in overview
    assert not re.search(r"\b(?:BEH|CP|CROSS)[.-][\u4e00-\u9fff]", overview + verification)
    section = verification.split('<a id="plan-views"></a>')[1].split('<a id="plan-review"></a>')[0]
    views = re.findall(r"```mermaid\n(.*?)\n```", section, re.DOTALL)
    for root, view in zip(("TP", "FEAT"), views, strict=True):
        assert re.match(rf"flowchart\s+\w+\s+{root}\b", view)
        for label in (
            "TP",
            "FEAT",
            "(TP, SCN, BEH.CHK)",
            "验证关联",
            "CP.BIN",
            "CROSS.BIN",
            "OPEN",
            "SRC",
        ):
            assert label in view
    assert "L1:FEAT" in views[1] and "L2:FEAT" in views[1]
    assert "BEH × SCN" in views[1]

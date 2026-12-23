"""Validate declarations when Skill discovery is enabled."""
import pytest
import yaml

from ucagent.core.tools.skill import _scan_skills


@pytest.mark.parametrize("patch", [
    {"name": "different"}, {"name": "invalid name"}, {"name": 1}, {"description": " "},
    {"description": "x" * 1025}, {"metadata": []}, {"metadata": {"count": 3}},
])
def test_invalid_skill_is_reported_with_its_path(tmp_path, patch):
    path = tmp_path / ".ucagent/skills/ext/demo/inspect/SKILL.md"
    path.parent.mkdir(parents=True)
    fields = {"name": "inspect", "description": "Inspect files", **patch}
    path.write_text("---\n" + yaml.safe_dump(fields) + "---\n")
    with pytest.raises(ValueError, match="inspect/SKILL.md"):
        _scan_skills(str(tmp_path))


def test_skill_ids_keep_plugin_scope(tmp_path):
    assert _scan_skills(str(tmp_path)) == []
    path = tmp_path / ".ucagent/skills/ext/demo/inspect/SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_text("---\nname: inspect\ndescription: Inspect files\nmetadata: {owner: demo}\n---\n")
    skill, = _scan_skills(str(tmp_path))
    assert skill["name"] == "ext/demo/inspect" and skill["metadata"] == {"owner": "demo"}

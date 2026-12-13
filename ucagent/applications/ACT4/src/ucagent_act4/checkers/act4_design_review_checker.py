"""Validate the filled table-driven design record, not execution or coverage evidence."""

from pathlib import Path

from markdown_it import MarkdownIt
from markdown_it.tree import SyntaxTreeNode
from ucagent import Checker

from ..xiangshan_bundle import safe_path


SECTIONS = ("Scope and native route", "Rule, coverage and observability",
            "Implementation and configuration", "Verification and remaining evidence")
COLUMNS = ["Rule", "Coverage target", "Stimulus", "Observation", "Defect distinguished"]


def visible_text(node):
    """Read visible inline text without treating Markdown structure or comments as answers."""
    return "".join(child.content for child in node.walk() if child.type in {"text", "code_inline"}).strip()


class ACT4DesignReviewChecker(Checker):
    """Require a filled suite-specific design record before accepting assets or delivery."""

    def __init__(self, suite: str, report_file: str, cfg=None):
        super().__init__()
        self.suite, self.report_file = suite, report_file

    def do_check(self, is_complete=False, **kwargs):
        """Read the live design report and identify an empty section or incomplete coverage row."""
        try:
            path = safe_path(Path(self.workspace), self.report_file)
            document = SyntaxTreeNode(MarkdownIt("commonmark").enable("table").parse(path.read_text(encoding="utf-8")))
            title = f"{self.suite} native asset design record"
            if not document.children or document.children[0].tag != "h1" or visible_text(document.children[0]) != title:
                raise ValueError(f"Expected the report title: {title}")
            sections = {}
            current = None
            for node in document.children[1:]:
                if node.tag == "h2":
                    current = visible_text(node)
                    if current in sections:
                        raise ValueError(f"Duplicate section: {current}")
                    sections[current] = []
                elif current:
                    sections[current].append(node)
            if tuple(sections) != SECTIONS:
                raise ValueError("Expected these sections in order: " + "; ".join(SECTIONS))
            for name in (SECTIONS[0], *SECTIONS[2:]):
                if not any(visible_text(node) for node in sections[name] if node.type != "heading"):
                    raise ValueError(f"Fill the empty section: {name}")
            tables = [node for node in sections[SECTIONS[1]] if node.type == "table"]
            if len(tables) != 1 or [visible_text(cell) for cell in tables[0].walk() if cell.type == "th"] != COLUMNS:
                raise ValueError("Use the design table columns: " + ", ".join(COLUMNS))
            rows = [row for body in tables[0].children if body.type == "tbody" for row in body.children]
            if not rows:
                raise ValueError("The design table has no rule-to-coverpoint rows")
            for index, row in enumerate(rows, start=1):
                for column, cell in zip(COLUMNS, row.children, strict=True):
                    if not visible_text(cell):
                        raise ValueError(f"Fill design table row {index}, column {column}")
            return True, {"artifact": self.report_file, "design_rows": len(rows)}
        except (OSError, ValueError) as error:
            return False, {"error_code": "act4_instruction_design", "error": str(error)[:500], "artifact": self.report_file,
                           "next_action": "Fill the named design record using guide_doc/design/native_asset_design_example.md for its layout. Record unmeasured outcomes as such, then retry Check."}

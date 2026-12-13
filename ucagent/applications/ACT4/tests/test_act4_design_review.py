"""Protect the editable design skeleton without accepting it as a finished record."""

from pathlib import Path

import pytest

from ucagent_act4.checkers.act4_design_review_checker import ACT4DesignReviewChecker


EXAMPLE = Path(__file__).resolve().parents[1] / 'src/ucagent_act4/guide_doc/design/native_asset_design_example.md'


@pytest.mark.parametrize('mutation,expected', [
    ('missing', 'design_review.md'), ('wrong_suite', 'Zba native asset design record'),
    ('no_rows', 'no rule-to-coverpoint rows'), ('empty_cell', 'row 1, column Observation'),
    ('unfinished', 'Implementation and configuration'), ('duplicate_section', 'Duplicate section'),
])
def test_incomplete_design_identifies_the_artifact_and_repair(tmp_path, mutation, expected):
    """Re-read the design on every check; headings, empty rows and comments cannot fill it."""
    report = tmp_path / 'design_review.md'
    text = EXAMPLE.read_text()
    row = next(line for line in text.splitlines() if line.startswith('| sh1add_op'))
    if mutation == 'wrong_suite':
        text = text.replace('# Zba native', '# Other native')
    elif mutation == 'no_rows':
        text = text.replace(row, '')
    elif mutation == 'empty_cell':
        cells = row.split('|')
        cells[4] = '<!-- not an observation -->'
        text = text.replace(row, '|'.join(cells))
    elif mutation == 'unfinished':
        start = text.index('\n\n', text.index('## Implementation and configuration'))
        end = text.index('## Verification and remaining evidence')
        text = text[:start] + '\n\n<!-- to be filled -->\n\n' + text[end:]
    elif mutation == 'duplicate_section':
        text += '\n## Scope and native route\n'
    if mutation != 'missing':
        report.write_text(text)
    checker = ACT4DesignReviewChecker('Zba', report.name).set_workspace(str(tmp_path))
    passed, result = checker.do_check(is_complete=True)
    assert not passed and result['artifact'] == report.name and expected in result['error'] and result['next_action']
    report.write_text(EXAMPLE.read_text())
    assert checker.do_check(is_complete=True) == (True, {'artifact': report.name, 'design_rows': 1})

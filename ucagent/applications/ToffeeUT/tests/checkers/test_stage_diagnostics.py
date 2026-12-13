"""Protect the Chinese stage diagnosis in the same result consumed by Check, Complete and audit."""

import json
import re

import pytest

from toffee_ut import cli
from toffee_ut.checkers.project_audit import audit_project
from toffee_ut.checkers import (ToffeeUTAdoptionAssetChecker, ToffeeUTAdoptionHandoffChecker,
                                ToffeeUTAdoptionTaskChecker, ToffeeUTCandidateFixChecker,
                                ToffeeUTCaseReproductionChecker, ToffeeUTChecker,
                                ToffeeUTFollowupChecker, ToffeeUTReviewFixChecker,
                                ToffeeUTReviewIntakeChecker, ToffeeUTReviewPublishChecker,
                                ToffeeUTReviewReproduceChecker)
from toffee_ut.checkers.rules import PHASE_MODULE, phase_guidance
from toffee_ut.checkers.rules.phase_catalog import PROJECT_PHASES, WORKFLOW_GUIDANCE
from toffee_ut.checkers.results import exception_failure, stage
from ucagent.util.config import Config


def assert_diagnosis(result):
    """Require three separately readable facts while leaving raw source and library text untouched."""
    assert result['ok'] is False and result['error_code']
    for field in ('error', 'impact', 'next_action'):
        assert re.search(r'[\u3400-\u9fff]', result[field]), (field, result)
        assert len(result[field]) <= 2000


@pytest.mark.parametrize('phase', sorted(PHASE_MODULE))
def test_missing_inputs_explain_every_project_phase(tmp_path, phase):
    """No public project audit may report English-only failure or claim success on absent evidence."""
    result = audit_project(tmp_path, 'Block', phase=phase)
    assert result['phase'] == phase
    assert_diagnosis(result)


def test_registered_workflow_phases_have_concrete_recovery():
    """Auxiliary workflows share the same result contract as the project audits."""
    from toffee_ut.checkers.rules import adoption, bug_review, case_publication

    assert sum(map(len, PROJECT_PHASES.values())) == len(PHASE_MODULE), 'A phase has two rule modules'
    assert WORKFLOW_GUIDANCE.keys() == adoption.STAGES.keys() | bug_review.STAGES.keys() | case_publication.STAGES.keys()
    assert WORKFLOW_GUIDANCE.keys().isdisjoint(PHASE_MODULE)
    for phase in PHASE_MODULE.keys() | WORKFLOW_GUIDANCE.keys():
        impact, recovery = phase_guidance(phase)
        assert all(re.search(r'[\u3400-\u9fff]', text) for text in (impact, recovery)), phase


@pytest.mark.parametrize('checker', [
    lambda: ToffeeUTAdoptionTaskChecker(dut='Block'),
    lambda: ToffeeUTAdoptionAssetChecker(dut='Block'),
    lambda: ToffeeUTAdoptionHandoffChecker(dut='Block'),
    lambda: ToffeeUTReviewIntakeChecker(),
    lambda: ToffeeUTReviewReproduceChecker(),
    lambda: ToffeeUTReviewFixChecker(),
    lambda: ToffeeUTReviewPublishChecker(),
    lambda: ToffeeUTCaseReproductionChecker('ut_project', 'Block', Config({'runtime_options': {}})),
    lambda: ToffeeUTCandidateFixChecker('ut_project', 'Block', Config({'runtime_options': {}})),
    lambda: ToffeeUTFollowupChecker('ut_project', 'Block', Config({'runtime_options': {}})),
])
def test_auxiliary_checker_failures_are_explained_in_chinese(tmp_path, checker):
    """Every CASE and adoption gate reports the missing input and its next action, not a bare code."""
    passed, result = checker().set_workspace(str(tmp_path)).do_check()
    assert not passed
    assert_diagnosis(result)


def test_every_authored_stage_failure_is_chinese():
    """Static review of authored failure branches catches an English-only diagnostic before it ships."""
    import ast
    from pathlib import Path

    root = Path(__file__).parents[2] / 'src/toffee_ut'
    offenders = []
    files = sorted((root / 'checkers').rglob('*.py'))
    assert root / 'checkers/rules/specification.py' in files
    for path in files:
        for node in ast.walk(ast.parse(path.read_bytes())):
            if not isinstance(node, ast.Call):
                continue
            attribute = isinstance(node.func, ast.Attribute) and node.func.attr == 'failure'
            direct = isinstance(node.func, ast.Name) and node.func.id == 'failure'
            if not (attribute or direct):
                continue
            offset = 1 if attribute else 2
            for index in (offset, offset + 1):
                if len(node.args) <= index:
                    continue
                text = ' '.join(item.value for item in ast.walk(node.args[index])
                                if isinstance(item, ast.Constant) and isinstance(item.value, str))
                if text and not any('\u3400' <= char <= '\u9fff' for char in text):
                    offenders.append(f'{path.name}:{node.lineno}')
    assert not offenders, offenders


def test_checker_and_cli_preserve_the_same_missing_file(tmp_path, capsys):
    """A stage failure preserves its exact file and instructions on both sides of the CLI boundary."""
    checker = ToffeeUTChecker('dut', dut='Block').set_workspace(str(tmp_path))
    passed, result = checker.do_check()
    assert checker.do_check(is_complete=True) == (passed, result)
    assert not passed and result['artifact'].endswith('docs/spec/design/Block.md')
    assert cli.main(['audit', str(tmp_path), 'Block', '--phase', 'dut']) == 1
    assert json.loads(capsys.readouterr().out) == result


def test_invalid_json_retains_location_and_original_parser_detail():
    """A parse error is actionable even if the underlying parser's language differs."""
    with pytest.raises(json.JSONDecodeError) as error:
        json.loads('{\n"duts": ]}')
    result = exception_failure('inputs', 'UT_STAGE_EVIDENCE_MISSING', error.value, artifact='workspace.json')
    assert_diagnosis(result)
    assert (result['artifact'], result['line'], result['column']) == ('workspace.json', 2, 9)
    assert result['detail'] == error.value.msg


def test_external_failure_is_distinct_from_a_checker_fault():
    """External wording stays inspectable; an internal fault cannot be reported as a bad DUT."""
    @stage('intake', 'UT_REVIEW_INTAKE_INVALID', '核对交接材料和选定的用例。')
    def check(exception):
        """Stand in for a dependency whose exact error text is outside the plugin's control."""
        raise exception

    external = check(ValueError('external reader rejected version 11'))
    assert_diagnosis(external)
    assert external['detail'] == 'external reader rejected version 11' and external['detail'] not in external['error']
    internal = check(RuntimeError('reader crashed'))
    assert_diagnosis(internal)
    assert internal['error_code'] == 'UT_CHECKER_INTERNAL' and internal['detail'] == 'reader crashed'

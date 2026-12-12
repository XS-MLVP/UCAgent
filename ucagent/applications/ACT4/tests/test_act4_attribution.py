"""Exercise ACT4 source attribution against actual imported and working files."""

import pytest

from ucagent_act4.attribution import SOURCE_COMMENT, SOURCE_MARKER, validate_source_attribution
from ucagent_act4.checkers.act4_review_checker import tree_state


GENERATOR = 'generators/testgen/src/testgen/priv/extensions/Example.py'
FORMATTER = 'generators/testgen/src/testgen/formatters/types/example.py'
HEADER = SOURCE_COMMENT + '\n'
CODE = 'def generate():\n    return 1\n'


def check_sources(workspace, original, working):
    for directory, entries in [('original', original), ('working', working)]:
        root = workspace / directory
        root.mkdir()
        for name, text in entries.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8')
    original_root, working_root = workspace / 'original', workspace / 'working'
    validate_source_attribution(original_root, working_root, tree_state(original_root), tree_state(working_root))


@pytest.mark.parametrize('name', [GENERATOR, FORMATTER])
def test_new_generator_header(tmp_path, name):
    check_sources(tmp_path, {}, {name: '#!/usr/bin/env python3\n# SPDX-License-Identifier: BSD-3-Clause\n' + HEADER + CODE})


@pytest.mark.parametrize('text', [CODE, CODE + HEADER, HEADER * 2 + CODE, '"""\n' + HEADER + '"""\n' + CODE,
                                  f'# {SOURCE_MARKER}\n' + CODE])
def test_missing_duplicate_or_nonheader_credit_is_rejected(tmp_path, text):
    with pytest.raises(ValueError, match='new generator header'):
        check_sources(tmp_path, {}, {GENERATOR: text})


@pytest.mark.parametrize('name', ['tests/rv64i/Example.S', 'coverpoints/Example.svh', 'testplans/Example.yaml',
                                  'generators/testgen/src/testgen/priv/extensions/__init__.py'])
@pytest.mark.parametrize('text', [HEADER, f'# {SOURCE_MARKER}\n'])
def test_no_attribution_in_outputs_or_metadata(tmp_path, name, text):
    with pytest.raises(ValueError, match='Remove the added'):
        check_sources(tmp_path, {}, {name: text})


def test_existing_generator_credit_is_not_reassigned(tmp_path):
    with pytest.raises(ValueError, match='Remove the added'):
        check_sources(tmp_path, {GENERATOR: CODE}, {GENERATOR: HEADER + CODE.replace('1', '2')})


def test_existing_and_copied_sources_retain_attribution(tmp_path):
    check_sources(tmp_path, {GENERATOR: HEADER + CODE, 'seed.py': CODE},
                  {GENERATOR: HEADER + CODE.replace('1', '2'), FORMATTER: CODE})


def test_adding_header_does_not_turn_a_copy_into_a_new_generator(tmp_path):
    with pytest.raises(ValueError, match='copy of an imported source'):
        check_sources(tmp_path, {'seed.py': CODE}, {FORMATTER: HEADER + CODE})

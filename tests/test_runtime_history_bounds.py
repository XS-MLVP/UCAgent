"""Operation history remains queryable without retaining completed worker objects."""
from test_runtime_operations import runtime


def test_many_completions_are_archived_and_pageable(runtime):
    """Thousands of finished commands leave only active ownership in memory."""
    _, owner, _ = runtime
    first = None
    for index in range(2000):
        row = owner.record_result('query', {'index': index}, session_id='session')
        first = first or row['id']
    assert len(owner._records) == 0
    assert owner.get(first)['result'] == {'index': 0}
    assert owner.cancel(first)['state'] == 'succeeded'
    assert len(owner.list()) == 100
    cursor, page = owner.completed_since(0, session_id='session', limit=32)
    assert cursor == 32 and [row['result']['index'] for row in page] == list(range(32))
    assert owner.list(active=True) == []

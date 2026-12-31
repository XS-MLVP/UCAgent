"""Render the upstream-facing ACT4 submission message, separate from local review evidence."""

import re

from .attribution import PR_COAUTHOR

EXPERT_REVIEW = 'and Reviewed by Expert [TO FILL]'


def render_pr_message(title, body, context):
    """Render a structured claim with co-authorship and a pending expert review marker."""
    def line(value, field):
        """Keep authored content on one line and reserve identity trailers for the submitter."""
        if not isinstance(value, str) or not value.strip() or len(value.strip().splitlines()) != 1:
            raise ValueError(f'{context}: write {field} as one nonempty English line')
        if re.search(r'\b(?:co-authored-by|signed-off-by|reviewed-by)\s*:|\breviewed by expert\b', value, re.IGNORECASE):
            raise ValueError(f'{context}: remove trailers from {field}; credit and the pending expert review line are automatic')
        return value.strip()

    title = line(title, 'title')
    if not re.fullmatch(r'[A-Za-z0-9][\w./+ -]*: \S.*', title):
        raise ValueError(f'{context}: use a title of the form "component: one-line claim"')
    fields = ('problem', 'cause', 'changes', 'impact', 'reproduce', 'conflicts')
    if not isinstance(body, dict) or set(body) != set(fields):
        raise ValueError(f'{context}: body must map {", ".join(fields)} to the submission details')
    changes = body['changes']
    if not isinstance(changes, list) or not 3 <= len(changes) <= 5:
        raise ValueError(f'{context}: give 3–5 checkable changes for this claim')
    changes = [line(change, 'changes') for change in changes]
    if len({change.casefold() for change in changes}) != len(changes):
        raise ValueError(f'{context}: give distinct checkable changes, not repeated bullets')
    problem, cause, impact, reproduce, conflicts = (line(body[field], field) for field in fields if field != 'changes')
    if not re.search(r'\bnorm:[\w.-]+|[\w./-]+:[1-9]\d*\b', cause):
        raise ValueError(f'{context}: anchor the cause to a concrete norm:<id> or file:line')
    for claim in (title, problem, cause, *changes, impact, conflicts):
        if re.search(r'\d\s*%', claim) and not re.search(r'\d[\d,]*\s*/\s*[1-9][\d,]*', claim):
            raise ValueError(f'{context}: include the numerator/denominator with the percentage in the same claim')
    paragraphs = [problem, f'Cause: {cause}', '\n'.join(f'- {change}' for change in changes),
                  f'Scope: {impact}\nReproduce: `{reproduce}`', f'Conflicts: {conflicts}', f'{PR_COAUTHOR}\n{EXPERT_REVIEW}']
    text = '\n\n'.join(paragraphs)
    if len(text) > 1000:
        raise ValueError(f'{context}: shorten the {len(text)}-character body to 1000 characters including both credit lines')
    return f'{title}\n\n{text}\n'

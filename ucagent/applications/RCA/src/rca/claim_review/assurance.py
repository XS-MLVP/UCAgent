"""Evidence sufficiency for a particular claim, independent of patch outcomes."""

from collections import defaultdict

from ..validation import fingerprint


def check_conditions(plan, claim_id, cases, gaps, issues, goal, assessment):
    """An observed premise is necessary, never sufficient. Do not extrapolate between scopes."""
    scope = plan.claim_scopes.get(claim_id, 'unit')
    for key, row in cases.items():
        check = row.get('premise_check')
        if key in plan.premise_checks and not check:
            raise ValueError('Missing result for a registered premise')
        if check:
            if check['scope'] != plan.premise_checks[key].scope:
                raise ValueError('Wrong scope for a registered premise')
            if check['scope'] == 'unit' or scope == 'integration':
                if check['status'] != 'observed':
                    issues[key].append('premise_' + check['status'])
        if scope == 'integration' and goal == 'confirmed':
            independent_path = row.get('path_check')
            if independent_path:
                if independent_path['status'] != 'observed':
                    issues[key].append('integration_path_' + independent_path['status'])
            elif not check or check['scope'] != 'integration':
                issues[key].append('integration_premise_missing')
            path = assessment.checks.get(key) if assessment else None
            if (
                not path
                or not plan.interface_anchor
                or not plan.interface_rtl
                or path.producer.path not in plan.interface_rtl
                or path.consumer.path not in plan.interface_rtl
            ):
                issues[key].append('integration_path_missing')
    if scope == 'integration' and not cases:
        gaps.append('integration_case_missing')


def _authority(facts, plan, claim):
    """The role of a document is declared, not inferred from a file name or a verdict."""
    binding = plan.bindings.get(claim.claim_id)
    intent = plan.intent_supplement
    extra = (
        {intent.design.path, intent.clarification.path} if intent and facts.get('intent_evidence') else set()
    )
    result = []
    for ref in claim.spec:
        role = 'design_intent' if ref.path in extra else plan.source_roles.get(ref.path, 'specification')
        result.append(
            dict(
                path=ref.path,
                line=ref.line,
                sha256=facts['files'][ref.path]['sha256'],
                role=role,
                primary=bool(binding and ref.path == binding.spec_path and ref.line == binding.spec_line),
            )
        )
    if facts.get('schema',0) >= 9:
        claim_info = facts.get('contracts', {}).get('claims', {}).get(claim.claim_id, {})
        for note in claim_info.get('note_context', []):
            for row in result:
                if row['path'] == note['path'] and row['line'] in note['cited']:
                    row['context'] = note
    return result


def _counterchecks(row):
    """Report exactly what was checked, including cases where an alternative survived."""
    checks = {}
    for field in (
        'premise_check',
        'progress_proof',
        'isolation',
        'scope_check',
        'transactions',
        'oracle_diagnostic',
    ):
        if field in row:
            value = row[field]
            checks[field] = dict(status=value['status'], evidence=fingerprint(value))
            if field == 'premise_check':
                checks[field].update(scope=value['scope'], gaps=value['gaps'], samples=value['samples'])
    return checks


# The order makes independently reproducible, low-cost discriminators visible first.
_ACTIONS = {
    'identity': '核对源文件、原版签名、首错阶段、复跑节点和种子。',
    'premise': '用原始首错前的有效事务核对必要条件，区分命中、故障、未命中与空闲载荷。',
    'reachability': '追溯输入生产端及消费使能，另用合法输入构造单变量对照。',
    'transaction': '按真实协议统计复位后的握手、响应与延迟，不补造 ready。',
    'nonprogress': '核对合法入态、保持集、所有退出与同构建正对照，区分时限与最终进展。',
    'oracle': '核实失败表达式和采样点，按同一首错独立审核测试要求，保留分歧。',
    'references': '恢复缺失、歧义或截断的规范依赖，核对版本和确切原文。',
    'authority': '分别查找模块合同、接口义务及可校验的设计意图，禁止以修复通过补出义务。',
    'conflict': '定位双方相反解释的原始条款和适用范围，核查支持与反证。',
    'mechanism': '用独立原生对照或归纳证明排除替代解释。单次失败不能确立机制。',
    'independent_case': '保留原判据问题，另选合法且有独立义务的签名案例复核同一属性。',
}


def _action(reason):
    if reason.startswith('integration_path_'):
        return 'reachability'
    if 'premise' in reason:
        return 'premise'
    if 'nonprogress' in reason or 'deadline' in reason:
        return 'nonprogress'
    if 'unmatched_response' in reason:
        return 'transaction'
    if any(
        k in reason
        for k in (
            'missing_response_pin',
            'reversed_port',
            'interface',
            'stimulus',
            'timing',
            'observation',
            'consumer',
            'producer',
            'integration',
        )
    ):
        return 'reachability'
    if any(k in reason for k in ('reference', 'dependency', 'citation')):
        return 'references'
    if any(k in reason for k in ('unsigned', 'native', 'no_signed', 'unverified_observation')):
        return 'identity'
    if any(k in reason for k in ('different_clause', 'conflict', 'counterevidence', 'copied_test')):
        return 'conflict'
    if 'test' in reason or 'oracle' in reason or 'assertion' in reason:
        return 'oracle'
    return 'authority'


def evaluate_support(facts, plan, claim, assessment, decision, assessment_gaps):
    """Compute a separate release recommendation. Never alter the trial's original allegation."""
    key = claim.claim_id
    scope = plan.claim_scopes.get(key, 'unit')
    cases = {s: facts['cases'][s] for s in claim.case_refs}
    tasks = defaultdict(set)
    counters, paths = {}, {}
    authority = _authority(facts, plan, claim)
    primary_note = any(x['primary'] and x.get('context', {}).get('kind') == 'explanatory_note'
                       for x in authority)
    reasons = set(assessment_gaps['clause_gaps'])
    if primary_note:
        reasons.add('primary_explanatory_note')
    for gap in reasons:
        tasks[_action(gap), None].add(gap)
    for selector, case in cases.items():
        counters[selector] = _counterchecks(case)
        role = assessment.checks.get(selector) if assessment else None
        external = set(plan.interface_rtl)
        paths[selector] = {
            'producer': bool(role and role.producer.path in external),
            'consumer': bool(role and role.consumer.path in external),
            'observed_window': bool(
                role
                and role.timing not in ('unknown', 'invalid')
                and role.observation in ('required_output', 'consumed')
            ),
        }
        for gap in assessment_gaps['case_confirmation_gaps'][selector]:
            reasons.add(gap)
            if decision['violation'] != 'refuted':
                tasks[_action(gap), selector].add(gap)
        if case.get('premise_check', {}).get('scope') == 'integration' and scope == 'unit':
            paths[selector]['integration_premise'] = case['premise_check']['status']
        if scope == 'integration' and not all(paths[selector].values()):
            tasks['reachability', selector].add('unbound_integration_endpoints')
        if (
            decision['violation'] != 'refuted'
            and decision['test_assessment']['cases'][selector]['status'] == 'invalid'
        ):
            tasks['independent_case', selector].add('invalid_test')
    if decision['violation'] == 'confirmed' and decision['mechanism']['status'] != 'established':
        tasks['mechanism', None].add('no_independent_causal_proof')
    if decision['violation'] == 'refuted':
        status = 'rebutted'
        # A refuted deadline is not an answer to the different liveness question.
        tasks.clear()
        for selector in cases:
            if (
                facts['semantics']['tests'][selector].get('timeout')
                and 'progress_proof' not in cases[selector]
            ):
                tasks['nonprogress', selector].add('separate_liveness_question')
    elif decision['violation'] == 'confirmed':
        # Only an independently rechecked controlled proof receives causal credit.
        # No approval, majority opinion or successful patch has this effect.
        supported = (
            decision['observation']['status'] == 'reproduced'
            and decision['mechanism']['status'] == 'established'
            and decision['contract']['status'] == 'requires_expected'
            and not reasons
            and not tasks
            and bool(cases)
            and bool(facts.get('independent'))
        )
        status = 'supported' if supported else 'contract_only'
    elif (
        decision['test_assessment']['status'] == 'disputed'
        or decision['contract']['status'] == 'disputed'
        or any(
            'conflict' in r
            or r in ('different_clause_assessments', 'unresolved_counterevidence', 'premise_contradicted')
            for r in reasons
        )
    ):
        status = 'contested'
    else:
        status = 'needs_evidence'
    if primary_note and status == 'rebutted':
        status = 'needs_evidence'
        tasks['authority', None].add('primary_explanatory_note')
    if any('error' in info for info in facts['files'].values()):
        status = 'needs_evidence'
        tasks['identity', None].add('incomplete_sources')
    todo = []
    for (action, selector), gaps in sorted(
        tasks.items(), key=lambda x: (list(_ACTIONS).index(x[0][0]), x[0][1] or '')
    ):
        item = dict(action=action, case=selector, reasons=sorted(gaps), request=_ACTIONS[action])
        if selector:
            case = cases[selector]
            item.update(
                node=case['nodeid'], original=case['original_signature'], first_failure=case['first_failure']
            )
        if 'primary_explanatory_note' in gaps:
            item['request'] = '主引文在说明块中。另行核验适用的约束条款和对象范围，保留说明原文及分歧。'
        if action in ('authority', 'conflict', 'references'):
            item['pinned_clauses'] = [dict(path=ref.path, line=ref.line) for ref in claim.spec]
            if action == 'references':
                item['missing'] = facts.get('contracts', {}).get('claims', {}).get(key, {}).get('gaps', [])
        if selector:
            item['first_site'] = case.get('location')
            if action in ('transaction', 'premise', 'reachability'):
                item['pins'] = sorted(facts['contracts']['cases'][selector]['ports'])
        todo.append(item)
    return dict(
        status=status,
        scope=scope,
        authority=authority,
        counterchecks=counters,
        interface_paths=paths,
        actions=todo,
        stop='needs_new_evidence' if todo else 'scope_exhausted',
    )

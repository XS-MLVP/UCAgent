"""Audit the declared plan against the port inventory, without claiming measured coverage."""

from collections import defaultdict

from .verification_model import VerificationModel


def plan_audit(model: VerificationModel, *, limit: int = 8) -> dict:
    """Count distinct objects, retaining bounded examples of missing decisions for callers."""
    if type(limit) is not int or limit < 1:
        raise ValueError("limit must be a positive integer")
    excluded = {port for item in model.scope_exclusions for port in item.ports}
    related = set()
    checked = set()
    implementation_only = []
    missing_outputs = []
    behavior_gaps = []
    comparisons = defaultdict(set)
    for _, row in model.obligations():
        comparisons[row.check].update(model.effective_checked_ports(row))
    for name, rule in model.behaviors.items():
        related.update(rule.ports)
        if not any(model.sources[key].normative for key in rule.sources):
            implementation_only.append(name)
        compared = set()
        for method in rule.checks:
            outputs = comparisons[f"{name}.{method}"]
            compared.update(outputs)
            if not outputs:
                missing_outputs.append(f"{name}.{method}")
        checked.update(compared)
        gaps = [port for port in rule.ports if port not in compared
                and model.ports[port].shape.startswith(('O/', 'IO/'))]
        if gaps:
            behavior_gaps.append({'behavior': name, 'count': len(gaps), 'examples': gaps[:limit]})

    groups = defaultdict(list)
    outputs = 0
    for name, port in model.ports.items():
        if name in excluded or not port.shape.startswith(("O/", "IO/")):
            continue
        outputs += 1
        if name not in checked:
            groups[port.group].append(name)

    pending = []
    internal = []
    integration = []
    environment = []
    for name, target in model.testpoints.items():
        requirements = [model.effective_prerequisites(name, row) for row in target.bindings]
        if None in requirements:
            pending.append(name)
        if any(item and item.observation == 'internal' for item in requirements):
            internal.append(name)
        if any(item and item.scope == 'integration' for item in requirements):
            integration.append(name)
        if any(item and item.environment for item in requirements):
            environment.append(name)

    def examples(items):
        return {"count": len(items), "examples": items[:limit]}

    issue_only = [port for port in model.ports if port not in related and port not in excluded]
    unplanned = [name for name, rule in model.behaviors.items() if not rule.checks]
    return {
        "status": "partial" if groups or behavior_gaps or pending or model.issues or unplanned else "accounted",
        "ports": len(model.ports), "related_ports": len(related), "excluded_ports": len(excluded),
        "issue_only_ports": examples(issue_only), "in_scope_outputs": outputs,
        "checked_outputs": len(checked), "unchecked_outputs": outputs - len(checked),
        "unchecked_group_count": len(groups),
        "unchecked_by_group": {group: examples(names) for group, names in list(groups.items())[:limit]},
        "unchecked_by_behavior": examples(behavior_gaps),
        "checks_without_outputs": examples(missing_outputs), "behaviors_without_checks": examples(unplanned),
        "implementation_only": examples(implementation_only), "issues": examples(list(model.issues)),
        "testpoints": len(model.testpoints), "unspecified_prerequisites": examples(pending),
        "internal_observation": examples(internal), "integration": examples(integration),
        "environment_required": examples(environment),
    }

"""DVSpec design and verification records, independent of document layout."""

from collections import defaultdict
from itertools import islice, pairwise, product
from math import prod
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, model_validator

from .knowledge import load_catalog
from .model_yaml import load_yaml_record

MODEL_VERSION = 10


def identifier(prefix: str):
    return Annotated[str, Field(pattern=rf"^{prefix}-[A-Z0-9]+(-[A-Z0-9]+)*$")]


SourceId = identifier("SRC")
FeatureId = identifier("FEAT")
BehaviorId = identifier("BEH")
ScenarioId = identifier("SCN")
PointId = identifier("CP")
CrossId = identifier("CROSS")
TargetId = identifier("TP")
IssueId = identifier("OPEN")
Slot = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$")]
CheckRef = Annotated[
    str, Field(pattern=r"^BEH-[A-Z0-9]+(-[A-Z0-9]+)*\.[a-z][a-z0-9_]*$")
]
BinRef = Annotated[
    str, Field(pattern=r"^(CP|CROSS)-[A-Z0-9]+(-[A-Z0-9]+)*\.[a-z][a-z0-9_]*$")
]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
LineNumber = Annotated[int, Field(ge=1)]
LineRange = Annotated[list[LineNumber], Field(min_length=2, max_length=2)]


class Record(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        str_min_length=1,
        hide_input_in_errors=True,
    )

    @model_validator(mode="after")
    def check_text(self):
        for field, value in self:
            values = value if isinstance(value, list) else [value]
            if isinstance(value, dict):
                values = [*value, *value.values()]
            for item in values:
                if isinstance(item, str) and (
                    not item.strip()
                    or len(item.splitlines()) != 1
                    or item != item.strip()
                    or "\0" in item
                ):
                    raise ValueError(f"{field}: 请用非空单行文字，去掉首尾空格")
        return self


class Source(Record):
    kind: Literal["implementation", "spec", "standard", "reference"]
    path: str
    sha256: Digest
    ranges: list[LineRange] = Field(min_length=1)
    locator: str | None = None
    basis: str

    @property
    def normative(self) -> bool:
        return self.kind in {"spec", "standard"}

    def covers(self, line: int) -> bool:
        return any(start <= line <= end for start, end in self.ranges)

    @model_validator(mode="after")
    def check_ranges(self):
        if self.kind == "implementation" and self.locator is not None:
            raise ValueError("locator 仅用于文字资料，实现源码用 ranges 定位")
        previous = None
        for start, end in self.ranges:
            if start > end:
                raise ValueError(f"ranges: 起始行 {start} 不能晚于结束行 {end}")
            if previous is not None and start <= previous + 1:
                raise ValueError("ranges: 按行号递增排列，合并重叠或相邻的区间")
            previous = end
        return self


class Port(Record):
    shape: str
    group: str
    domain: str
    description: str


class Feature(Record):
    """Explain one component and select the rules that a reader needs inline."""

    title: str
    parent: FeatureId | None = None
    summary: str
    highlights: list[BehaviorId] = Field(max_length=8)
    flow: str
    issues: list[IssueId] = Field(default_factory=list)


class ScopeExclusion(Record):
    sources: list[SourceId] = Field(min_length=1)
    ports: list[str] = Field(default_factory=list)
    reason: str


class Check(Record):
    sample: str
    observe: str
    compare: str
    checked_ports: list[str] = Field(default_factory=list)
    implementation_hint: str | None = None


class Latency(Record):
    min_cycles: int = Field(ge=0)
    max_cycles: int | None = Field(default=None, ge=0)
    assumptions: str

    @model_validator(mode="after")
    def check_window(self):
        if self.max_cycles is not None and self.max_cycles < self.min_cycles:
            raise ValueError("延迟窗口要求 min_cycles <= max_cycles，接受当拍计为 0")
        return self


class Cancellation(Record):
    when: str
    effect: str


class Transaction(Record):
    """Follow accepted requests to completion or cancellation in one clock domain."""

    clock: str
    edge: Literal["posedge", "negedge"]
    accept: str
    complete: str
    order: Literal["in_order", "per_id", "out_of_order"]
    match: Literal["fifo", "id", "reference"]
    request_keys: list[str] = Field(default_factory=list)
    response_keys: list[str] = Field(default_factory=list)
    correlation: str
    latency: Latency
    cancel: Cancellation | None = None
    progress_check: Slot

    @model_validator(mode="after")
    def check_matching(self):
        if self.match == "fifo" and self.order != "in_order":
            raise ValueError("按队首匹配只适用于 in_order；乱序时用 id 或 reference")
        if self.match == "id":
            if not self.request_keys or len(self.request_keys) != len(
                self.response_keys
            ):
                raise ValueError(
                    "按 ID 匹配需逐项对应的非空 request_keys 与 response_keys"
                )
            for keys in (self.request_keys, self.response_keys):
                if len(set(keys)) != len(keys) or self.clock in keys:
                    raise ValueError("同侧事务键不能重复，也不能使用时钟")
        elif self.request_keys or self.response_keys:
            raise ValueError("仅按 id 匹配时填写 request_keys 和 response_keys")
        return self


class Behavior(Record):
    feature: FeatureId
    flow: str
    when: str
    expect: str
    timing: str
    ports: list[str] = Field(min_length=1)
    sources: list[SourceId] = Field(min_length=1)
    checks: dict[Slot, Check]
    transaction: Transaction | None = None
    issues: list[IssueId] = Field(default_factory=list)

    def check_transaction(self, name: str, ports: dict[str, Port]):
        transaction = self.transaction
        if transaction is None:
            return
        if transaction.progress_check not in self.checks:
            raise ValueError(
                f"{name}: progress_check 需引用本行为 checks 中的完成性检查"
            )
        keys = [
            transaction.clock,
            *transaction.request_keys,
            *transaction.response_keys,
        ]
        missing = set(keys) - set(self.ports)
        if missing:
            raise ValueError(
                f"{name}: 时钟与事务键须在本行为 ports 中声明：{sorted(missing)}"
            )
        if not ports[transaction.clock].shape.endswith("/1"):
            raise ValueError(f"{name}: transaction.clock 必须是单比特时钟")
        for request, response in zip(
            transaction.request_keys, transaction.response_keys, strict=True
        ):
            width = ports[request].shape.partition("/")[2]
            if (
                not width.isdecimal()
                or width != ports[response].shape.partition("/")[2]
            ):
                raise ValueError(
                    f"{name}: 事务键 {request}、{response} 需为等宽向量，转换后匹配请用 reference"
                )


class Scenario(Record):
    title: str
    given: str
    steps: list[str] = Field(min_length=1)


class ScenarioReview(Record):
    behavior: BehaviorId
    scenario: ScenarioId
    decision: Literal["required", "excluded", "unknown"]
    basis: str
    issue: IssueId | None = None


class Value(Record):
    kind: Literal["value"]
    value: int | str


class Interval(Record):
    kind: Literal["range"]
    low: int
    high: int

    @model_validator(mode="after")
    def check_order(self):
        if self.low > self.high:
            raise ValueError("闭区间要求 low <= high")
        return self


class ValueSet(Record):
    kind: Literal["set"]
    values: list[int | str] = Field(min_length=2)

    @model_validator(mode="after")
    def check_members(self):
        if len(set(self.values)) != len(self.values):
            raise ValueError("集合中的取值不能重复")
        return self


class Wildcard(Record):
    kind: Literal["wildcard"]
    pattern: str = Field(pattern=r"^[01?]+$")

    def overlaps(self, other):
        return all(
            left == right or "?" in (left, right)
            for left, right in zip(self.pattern, other.pattern, strict=True)
        )


class Default(Record):
    kind: Literal["default"]


Step = Annotated[Value | Interval | ValueSet | Wildcard, Field(discriminator="kind")]


class Transition(Record):
    kind: Literal["transition"]
    steps: list[Step] = Field(min_length=2)
    guard: str | None = None

    def signature(self):
        steps = tuple(
            frozenset(step.values)
            if isinstance(step, ValueSet)
            else step.model_dump_json()
            for step in self.steps
        )
        return steps, self.guard


class CoverageDefinition(Record):
    """Separate the basis of a measurement from the reason for planning it."""

    sources: list[SourceId] = Field(default_factory=list)
    behaviors: list[BehaviorId] = Field(default_factory=list)
    rationale: str

    @model_validator(mode="after")
    def check_basis(self):
        if not self.sources and not self.behaviors:
            raise ValueError(
                "覆盖定义缺少依据，请在 sources 或 behaviors 中至少引用一项"
            )
        return self


class CoverageBin(Record):
    label: str
    policy: Literal["cover", "ignore", "illegal"] = "cover"
    at_least: int | None = Field(default=None, ge=1)
    reason: str | None = None
    sources: list[SourceId] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_policy(self):
        if self.policy == "cover":
            if self.at_least is None or "reason" in self.model_fields_set:
                raise ValueError("计入覆盖的分档需填写 at_least，不填排除理由 reason")
        elif not self.reason or not self.sources or "at_least" in self.model_fields_set:
            raise ValueError("忽略或非法分档必须说明 reason 和 sources，不填 at_least")
        return self


class Bin(CoverageBin):
    match: Annotated[
        Value | Interval | ValueSet | Wildcard | Default | Transition,
        Field(discriminator="kind"),
    ]


class Coverpoint(CoverageDefinition):
    sample: str
    expression: str
    iff: str | None = None
    bins: dict[Slot, Bin] = Field(min_length=1)

    @model_validator(mode="after")
    def check_partition(self):
        intervals = []
        symbols = {}
        transitions = set()
        masks = {}
        widths = set()
        fallback = None
        for name, slot in self.bins.items():
            match = slot.match
            parts = match.steps if isinstance(match, Transition) else [match]
            widths.update(
                len(part.pattern) for part in parts if isinstance(part, Wildcard)
            )
            if len(widths) > 1:
                raise ValueError(f"{name}: 通配模式必须等宽")
            if isinstance(match, Transition):
                key = match.signature()
                if key in transitions:
                    raise ValueError(f"{name}: 重复的时序分档")
                transitions.add(key)
            elif isinstance(match, Default):
                if fallback or slot.policy == "cover":
                    raise ValueError(
                        f"{name}: default 只能有一档，且只能忽略或报告非法"
                    )
                fallback = name
            elif isinstance(match, Wildcard):
                for previous, mask in masks.items():
                    if match.overlaps(mask):
                        raise ValueError(f"{name} 与 {previous} 的通配模式重叠")
                masks[name] = match
            elif isinstance(match, Interval):
                intervals.append((match.low, match.high, name))
            else:
                values = match.values if isinstance(match, ValueSet) else [match.value]
                for value in values:
                    if isinstance(value, int):
                        intervals.append((value, value, name))
                    elif value in symbols:
                        raise ValueError(f"{name} 与 {symbols[value]} 的取值重叠")
                    else:
                        symbols[value] = name
        if masks and (intervals or symbols):
            raise ValueError("通配模式请单独建点，固定值也用等宽位串表示")
        if fallback and not (masks or intervals or symbols):
            raise ValueError(f"{fallback}: default 需要同点的其他单次采样分档")
        intervals.sort()
        for previous, current in pairwise(intervals):
            if previous[1] >= current[0]:
                raise ValueError(f"{previous[2]} 与 {current[2]} 的取值重叠")
        return self


class CrossBin(CoverageBin):
    combinations: list[list[BinRef]] = Field(min_length=1)


class Cross(CoverageDefinition):
    points: list[PointId] = Field(min_length=2)
    mode: Literal["full", "selective"]
    scope: str | None = None
    iff: str | None = None
    bins: dict[Slot, CrossBin] = Field(min_length=1)

    def axes(self, points):
        return [
            [
                f"{point}.{name}"
                for name, slot in points[point].bins.items()
                if slot.policy == "cover"
            ]
            for point in self.points
        ]

    def validate_combinations(self, name, points):
        if len(set(self.points)) != len(self.points):
            raise ValueError(f"{name}: 交叉维度不能重复")
        for point in self.points:
            if point not in points:
                raise ValueError(f"{name}: 未定义 {point}")
        if len({points[point].sample for point in self.points}) != 1:
            raise ValueError(f"{name}: 交叉维度必须使用相同的 sample 采样事件")
        if self.mode == "selective" and not self.scope:
            raise ValueError(f"{name}: 选择性交叉需用 scope 说明选择范围与理由")
        axes = self.axes(points)
        choices = [set(axis) for axis in axes]
        seen = set()
        for key, slot in self.bins.items():
            if (
                self.mode == "full"
                and slot.policy == "cover"
                and len(slot.combinations) != 1
            ):
                raise ValueError(f"{name}.{key}: 完整交叉中每个计数分档只对应一个组合")
            for combination in slot.combinations:
                if len(combination) != len(axes):
                    raise ValueError(f"{name}.{key}: 按 points 顺序每个维度选一个分档")
                for ref, axis in zip(combination, choices, strict=True):
                    if ref not in axis:
                        raise ValueError(
                            f"{name}.{key}: {ref} 不属于该维度的可计数分档"
                        )
                pair = tuple(combination)
                if pair in seen:
                    raise ValueError(f"{name}.{key}: 重复的交叉组合 {pair}")
                seen.add(pair)
        missing = prod(map(len, axes)) - len(seen)
        if self.mode == "full" and missing:
            gaps = (pair for pair in product(*axes) if pair not in seen)
            raise ValueError(
                f"{name}: 完整交叉缺少 {missing} 个组合，补齐或说明排除依据：{list(islice(gaps, 3))}"
            )


class BindingRef(Record):
    """Pair a scenario and check with the target's known and pending coverage."""

    scenario: ScenarioId | None = None
    check: CheckRef
    bins: list[BinRef] = Field(default_factory=list)
    coverage_issues: list[IssueId] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_coverage(self):
        if len(self.bins) != len(set(self.bins)):
            raise ValueError("bins 中的分档不能重复，每个分档只列一次")
        if len(self.coverage_issues) != len(set(self.coverage_issues)):
            raise ValueError("coverage_issues 中的未决问题不能重复，每个问题只列一次")
        return self

    @property
    def behavior_id(self) -> str:
        return self.check.partition(".")[0]

    def identity(self, target: str):
        return target, self.scenario, self.check

    def references(self, target: str):
        """Index bins and open questions independently, never as a cross product."""
        key = self.identity(target)
        if not self.bins and not self.coverage_issues:
            yield (*key, None, None)
        for ref in self.bins:
            yield (*key, ref, None)
        for issue in self.coverage_issues:
            yield (*key, None, issue)


class PlanReference(BindingRef):
    target: TargetId

    def matches(self, index: set[tuple]) -> bool:
        return all(ref in index for ref in self.references(self.target))


class PlanLink(PlanReference):
    role: Literal["direct", "indirect", "condition"]
    via: str | None = None

    @model_validator(mode="after")
    def check_role(self):
        if (self.via is None) != (self.role == "direct"):
            raise ValueError("direct 不填 via；indirect 或 condition 必须用 via 说明观测路径或采样条件")
        return self


class CandidateReview(Record):
    subject: str
    pair: str
    sources: list[SourceId] = Field(min_length=1)
    basis: str
    decision: Literal["applicable", "excluded", "unknown"]
    plans: list[PlanLink] = Field(default_factory=list)
    issue: IssueId | None = None

    @model_validator(mode="after")
    def check_disposition(self):
        if bool(self.plans) != (self.decision == "applicable"):
            raise ValueError("applicable 必须填写非空 plans，其他判断不得关联计划")
        if len({link.identity(link.target) for link in self.plans}) != len(self.plans):
            raise ValueError("plans 不得重复引用同一关联，请合并分档和未决问题")
        if (self.issue is not None) != (self.decision == "unknown"):
            raise ValueError("unknown 必须用 issue 引用 OPEN，其他判断不得填写")
        return self


class Prerequisites(Record):
    scope: Literal["module", "integration"]
    observation: Literal["ports", "internal"]
    internal_signals: list[str] = Field(default_factory=list)
    environment: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_observation(self):
        if bool(self.internal_signals) != (self.observation == "internal"):
            raise ValueError("仅 observation=internal 必须列出 internal_signals；只看顶层端口时留空")
        if self.scope == "integration" and not self.environment:
            raise ValueError("integration 必须用 environment 说明联调对象与职责")
        for field in ("internal_signals", "environment", "assumptions"):
            values = getattr(self, field)
            if len(set(values)) != len(values):
                raise ValueError(f"{field} 不得重复")
        return self


class Binding(BindingRef):
    checked_ports: list[str] | None = Field(default=None, min_length=1)
    prerequisites: Prerequisites | None = None


class Testpoint(Record):
    goal: str
    priority: Literal["P0", "P1", "P2"]
    method: Literal["simulation", "formal", "review"]
    prerequisites: Prerequisites | None = None
    bindings: list[Binding] = Field(min_length=1)


class Issue(Record):
    question: str
    impact: str
    resolve: str
    kind: Literal["question", "conflict", "unspecified"] = "question"
    sources: list[SourceId] = Field(default_factory=list)
    ports: list[str] = Field(default_factory=list)
    scenario: ScenarioId | None = None
    observe: str | None = None

    @model_validator(mode="after")
    def check_investigation(self):
        if self.ports and not self.sources:
            raise ValueError("端口用途待确认时需在问题的 sources 中引用依据")
        if bool(self.scenario) != bool(self.observe) or (
            self.scenario and not self.sources
        ):
            raise ValueError("调查场景需同时给出 scenario、observe 和非空 sources")
        return self


class CsrField(Record):
    high: int = Field(ge=0)
    low: int = Field(ge=0)
    access: Literal['RO', 'WO', 'RW', 'reserved']
    reset: int | Literal['no_storage', 'no_reset'] | IssueId
    read: str
    write: str
    update: str
    source: SourceId
    checks: list[CheckRef] = Field(default_factory=list)
    exclusion: str | None = None


class CsrExclusion(Record):
    selector: str
    number: int = Field(ge=0, le=4095)
    decode: SourceId
    reason: str


class CsrView(Record):
    selector: str
    number: int = Field(ge=0, le=4095)
    decode: SourceId
    width: int = Field(gt=0)
    condition: str
    fields: dict[Slot, CsrField] = Field(min_length=1)


class VerificationModel(Record):
    version: Literal[MODEL_VERSION]
    module: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    config: str
    parameters: dict[str, int]
    generation_status: Literal["provided", "success", "partial"]
    baseline: str = Field(pattern=r"^([a-f0-9]{40}|[a-f0-9]{64})$")
    rtl_sha256: Digest
    overview: str
    terms: dict[str, str] = Field(default_factory=dict)
    features: dict[FeatureId, Feature] = Field(min_length=1)
    connections: dict[str, str]
    clock_reset: str
    ports: dict[str, Port]
    sources: dict[SourceId, Source] = Field(min_length=1)
    scope_exclusions: list[ScopeExclusion] = Field(default_factory=list)
    csr_views: dict[Slot, CsrView] = Field(default_factory=dict)
    csr_exclusions: list[CsrExclusion] = Field(default_factory=list)
    behaviors: dict[BehaviorId, Behavior] = Field(min_length=1)
    scenarios: dict[ScenarioId, Scenario]
    scenario_reviews: list[ScenarioReview]
    coverpoints: dict[PointId, Coverpoint]
    crosses: dict[CrossId, Cross]
    testpoints: dict[TargetId, Testpoint]
    issues: dict[IssueId, Issue]
    reviews: list[CandidateReview] = Field(default_factory=list)

    def bins(self):
        """Resolve qualified bin names from both ordinary and cross coverage."""
        return {
            f"{point}.{name}": slot
            for point, definition in (self.coverpoints | self.crosses).items()
            for name, slot in definition.bins.items()
        }

    def obligations(self):
        """Iterate each planned binding once, with its owning target ID."""
        for name, target in self.testpoints.items():
            for row in target.bindings:
                yield name, row

    def plan_index(self):
        """Return individual obligations for checking links to the plan."""
        return {
            ref for target, row in self.obligations() for ref in row.references(target)
        }

    def effective_checked_ports(self, row: Binding) -> list[str]:
        """Resolve the exact comparison set for one planned association."""
        if row.checked_ports is not None:
            return row.checked_ports
        behavior, method = row.check.split(".")
        return self.behaviors[behavior].checks[method].checked_ports

    def effective_prerequisites(self, target: str, row: Binding) -> Prerequisites | None:
        return row.prerequisites or self.testpoints[target].prerequisites

    def check_candidate_link(self, review: CandidateReview, link: PlanLink, row: Binding, location: str):
        subject = review.subject
        owner = f"{location} {subject} / {review.pair} → {link.target} / {link.scenario or '—'} / {link.check}"
        if subject in self.ports and subject not in self.behaviors[row.behavior_id].ports:
            raise ValueError(f"{owner}: 所关联行为的 ports 必须包含 {subject}")
        outputs = self.effective_checked_ports(row)
        if link.role == "direct" and subject not in outputs:
            options = [f'{target}/{other.scenario or "—"}/{other.check}' for target, other in self.obligations()
                       if subject in self.effective_checked_ports(other)]
            raise ValueError(f"{owner}: direct 的对象不在此关联的 checked_ports；核对实际比较它的关联 {options[:5]}，或说明间接观测路径")
        if link.role != "direct" and subject in outputs:
            raise ValueError(f"{owner}: 已列入 checked_ports，标注 direct 或修正比较范围")
        requirements = self.effective_prerequisites(link.target, row)
        if link.role == "indirect" and not outputs and not (requirements and requirements.internal_signals):
            raise ValueError(f"{owner}: indirect 需声明可比较的输出或内部观测信号")

    def targets_by_ref(self) -> dict[str, tuple[str, ...]]:
        """Index planned targets, including constituent bins of a cross, without counting hits."""
        slots = self.bins()
        refs = defaultdict(dict)
        for target, row in self.obligations():
            for key in (row.behavior_id, row.scenario, row.check, *row.coverage_issues, *row.bins):
                if key:
                    refs[key][target] = None
            for ref in row.bins:
                slot = slots[ref]
                if isinstance(slot, CrossBin):
                    for combination in slot.combinations:
                        for member in combination:
                            refs[member][target] = None
        return {key: tuple(targets) for key, targets in refs.items()}

    def feature_paths(self) -> dict[str, str]:
        children = defaultdict(list)
        for name, feature in self.features.items():
            if feature.parent and feature.parent not in self.features:
                raise ValueError(f"{name}: 未定义父功能 {feature.parent}")
            children[feature.parent].append(name)
        paths = {}
        stack = children[None][::-1]
        while stack:
            name = stack.pop()
            feature = self.features[name]
            prefix = paths[feature.parent] + " / " if feature.parent else ""
            paths[name] = prefix + feature.title
            stack.extend(reversed(children[name]))
        if len(paths) != len(self.features):
            missing = sorted(self.features.keys() - paths.keys())
            raise ValueError(f"功能父子关系存在环，检查 parent：{missing[:5]}")
        return paths

    def accounted_sources(self) -> set[str]:
        return {view.decode for view in self.csr_views.values()} | {
            field.source for view in self.csr_views.values() for field in view.fields.values()
        } | {item.decode for item in self.csr_exclusions} | {
            ref
            for records in (
                self.behaviors.values(),
                self.issues.values(),
                self.scope_exclusions,
            )
            for item in records
            for ref in item.sources
        }

    def check_csrs(self, require):
        planned = {row.check for _, row in self.obligations()}
        seen = set()
        excluded = set()
        for item in self.csr_exclusions:
            key = item.selector, item.number
            if key in excluded:
                raise ValueError(f'csr_exclusions: 重复排除 {key}')
            excluded.add(key)
            require('csr_exclusions', [item.decode], self.sources)
            if self.sources[item.decode].kind == 'reference':
                raise ValueError('csr_exclusions: 排除不能只引用背景资料')
        for name, view in self.csr_views.items():
            key = view.selector, view.number
            if key in excluded or (*key, view.condition) in seen:
                raise ValueError(f'csr_views.{name}: 编号已排除或同一条件下重复定义 {key}')
            seen.add((*key, view.condition))
            require(name, [view.decode], self.sources)
            if self.sources[view.decode].kind == 'reference':
                raise ValueError(f'{name}: 译码不能只引用背景资料')
            cursor = 0
            for slot, field in sorted(view.fields.items(), key=lambda item: item[1].low):
                owner = f'csr_views.{name}.{slot}'
                if field.low != cursor or not field.low <= field.high < view.width:
                    raise ValueError(f'{owner}: 位段重叠、遗漏或越界，应从 bit {cursor} 开始，保留位也须列出')
                cursor = field.high + 1
                if isinstance(field.reset, int):
                    if field.reset < 0 or field.reset.bit_length() > cursor - field.low:
                        raise ValueError(f'{owner}: 复位值超出字段位宽')
                elif field.reset.startswith('OPEN-'):
                    require(owner, [field.reset], self.issues)
                require(owner, [field.source], self.sources)
                if self.sources[field.source].kind == 'reference':
                    raise ValueError(f'{owner}: 字段不能只引用背景资料')
                if bool(field.checks) == bool(field.exclusion):
                    raise ValueError(f'{owner}: 给出已绑定 TP 的 checks 或具体的 exclusion 理由，二选一')
                require(owner, field.checks, planned)
            if cursor != view.width:
                raise ValueError(f'csr_views.{name}: 遗漏位段 {view.width - 1}:{cursor}')

    def check_scenario_reviews(self, require):
        planned = {
            (row.behavior_id, row.scenario)
            for _, row in self.obligations()
            if row.scenario
        }
        reviewed = set()
        for item in self.scenario_reviews:
            pair = item.behavior, item.scenario
            owner = f"{item.behavior} × {item.scenario}"
            if pair in reviewed:
                raise ValueError(f"{owner}: 重复评审，每个组合只作一次适用性判断")
            reviewed.add(pair)
            require(owner, [item.behavior], self.behaviors)
            require(owner, [item.scenario], self.scenarios)
            if bool(item.issue) != (item.decision == "unknown"):
                raise ValueError(f"{owner}: 仅 unknown 必须引用 issue")
            if item.issue:
                require(owner, [item.issue], self.issues)
                probe = self.issues[item.issue].scenario
                if probe and probe != item.scenario:
                    raise ValueError(f"{owner}: {item.issue} 的调查场景不一致")
            if item.decision == "required" and pair not in planned:
                raise ValueError(
                    f"{owner}: 必查但缺少 Binding，补上该场景下本行为的检查"
                )
            if item.decision != "required" and pair in planned:
                raise ValueError(f"{owner}: {item.decision} 与已有 Binding 矛盾")
        missing = planned - reviewed
        if missing:
            raise ValueError(
                f"已有 Binding 未评审，核对 scenario_reviews：{sorted(missing)[:5]}"
            )

    def check_source_locations(self, aliases: dict[str, str]):
        implementations = {self.rtl_sha256} | {
            source.sha256
            for source in self.sources.values()
            if source.kind == "implementation"
        }
        digests = {}
        locations = {}
        for name, source in self.sources.items():
            path = aliases.get(source.path, source.path)
            if digests.setdefault(path, source.sha256) != source.sha256:
                raise ValueError(
                    f"{name}: 同一文件 {path} 的摘要不一致，请核对本次采证"
                )
            location = path, tuple(map(tuple, source.ranges))
            if location in locations:
                raise ValueError(
                    f"{name} 与 {locations[location]} 引用相同位置，请复用 {locations[location]}，将不同结论写入各自的行为、覆盖定义或评审"
                )
            locations[location] = name
            if source.normative and source.sha256 in implementations:
                raise ValueError(
                    f"{name}: 独立规格与实现内容相同，请核对资料，不能用实现副本代替规格"
                )

    @model_validator(mode="after")
    def validate_graph(self, info: ValidationInfo):
        used = set()

        def require(owner, refs, choices):
            if len(set(refs)) != len(refs):
                raise ValueError(f"{owner}: 重复引用 {refs}")
            for ref in refs:
                if ref not in choices:
                    raise ValueError(f"{owner}: 未定义 {ref}")
                used.add(ref)

        def require_basis(owner, refs):
            require(owner, refs, self.sources)
            if refs and all(self.sources[key].kind == "reference" for key in refs):
                raise ValueError(
                    f"{owner}: 背景资料不能单独作为判定依据，请补充实现、规格或适用标准"
                )

        groups = {port.group for port in self.ports.values()}
        if groups != self.connections.keys():
            raise ValueError(
                f"connections 与端口分组不一致：{sorted(groups ^ self.connections.keys())[:10]}"
            )
        self.feature_paths()
        owners = {rule.feature for rule in self.behaviors.values()}
        parents = {section.parent for section in self.features.values()}
        for feature, section in self.features.items():
            require(feature, section.issues, self.issues)
            if (
                feature not in owners
                and feature not in parents
                and not any(self.issues[key].sources for key in section.issues)
            ):
                raise ValueError(f"{feature}: 末级功能需有行为或带来源的 OPEN")
            for name in section.highlights:
                if (
                    name not in self.behaviors
                    or self.behaviors[name].feature != feature
                ):
                    raise ValueError(
                        f"{feature}: highlights 只能引用本功能的行为，核实 {name}"
                    )
            if len(set(section.highlights)) != len(section.highlights):
                raise ValueError(f"{feature}: highlights 不能重复引用同一行为")
        self.check_source_locations((info.context or {}).get("source_aliases", {}))
        for name, rule in self.behaviors.items():
            if rule.feature not in self.features:
                raise ValueError(f"{name}: 在 features 中补充功能说明：{rule.feature}")
            require_basis(name, rule.sources)
            require(name, rule.issues, self.issues)
            if (
                len(set(rule.ports)) != len(rule.ports)
                or set(rule.ports) - self.ports.keys()
            ):
                raise ValueError(f"{name}: 端口重复或未定义：{rule.ports}")
            rule.check_transaction(name, self.ports)
            outputs = {port for port in rule.ports if self.ports[port].shape.startswith(("O/", "IO/"))}
            for method, check in rule.checks.items():
                invalid = set(check.checked_ports) - outputs
                if invalid or len(set(check.checked_ports)) != len(check.checked_ports):
                    raise ValueError(f"{name}.{method}: checked_ports 只能列出本行为中不重复的输出或双向端口：{sorted(invalid)[:5]}")
        checks = {
            f"{name}.{method}"
            for name, rule in self.behaviors.items()
            for method in rule.checks
        }
        slots = self.bins()
        for name, definition in (self.coverpoints | self.crosses).items():
            require(name, definition.behaviors, self.behaviors)
            if definition.behaviors:
                require(name, definition.sources, self.sources)
            else:
                require_basis(name, definition.sources)
        for name, cross in self.crosses.items():
            cross.validate_combinations(name, self.coverpoints)
        for name, slot in slots.items():
            require_basis(name, slot.sources)
        checked_behaviors = set()
        for name, target in self.testpoints.items():
            seen = set()
            for row in target.bindings:
                key = row.identity(name)
                if key in seen:
                    raise ValueError(
                        f"重复关联 {key}，同一目标、场景和检查只保留一项，分别合并 bins 和 coverage_issues"
                    )
                seen.add(key)
                require(name, [row.check], checks)
                if row.checked_ports is not None:
                    behavior, method = row.check.split(".")
                    declared = self.behaviors[behavior].checks[method].checked_ports
                    if len(set(row.checked_ports)) != len(row.checked_ports) or set(row.checked_ports) - set(declared):
                        raise ValueError(f"{key}: checked_ports 必须是不重复的 {row.check}.checked_ports 子集")
                checked_behaviors.add(row.behavior_id)
                if target.method == "simulation" and not row.scenario:
                    raise ValueError(f"{name}: 仿真需要 scenario")
                if row.scenario:
                    require(name, [row.scenario], self.scenarios)
                require(name, row.coverage_issues, self.issues)
                require(name, row.bins, slots)
                for ref in row.bins:
                    slot = slots[ref]
                    if slot.policy != "cover":
                        raise ValueError(
                            f"{name}: {ref} 为忽略或非法分档，不能作为命中目标"
                        )
                    if isinstance(slot, CrossBin):
                        for combination in slot.combinations:
                            used.update(combination)
        for name, rule in self.behaviors.items():
            if name not in checked_behaviors and not rule.issues:
                raise ValueError(
                    f"{name}: 没有验证目标，补正确性检查和目标或登记 OPEN 未决原因"
                )
        planned = {row.scenario for _, row in self.obligations()}
        self.check_csrs(require)
        covered = {port for rule in self.behaviors.values() for port in rule.ports}
        for name, issue in self.issues.items():
            require(name, issue.sources, self.sources)
            require(name, issue.ports, self.ports)
            covered.update(issue.ports)
            evidence = [self.sources[key] for key in issue.sources]
            has_spec = any(source.normative for source in evidence)
            has_implementation = any(
                source.kind == "implementation" for source in evidence
            )
            if issue.kind == "conflict" and not (has_spec and has_implementation):
                raise ValueError(f"{name}: 规格冲突需分别引用独立规格与实现依据")
            if issue.kind == "unspecified" and not has_implementation:
                raise ValueError(
                    f"{name}: 规格未说明的实现路径需要 implementation 依据"
                )
            if issue.scenario:
                if issue.scenario in planned:
                    raise ValueError(
                        f"{name}: 调查场景 {issue.scenario} 不可当作已定义预期的目标场景"
                    )
                require(name, [issue.scenario], self.scenarios)
                used.add(name)
        if self.reviews:
            pairs = {
                f"{row['behavior']}.{row['scenario']}"
                for row in load_catalog()["bindings"]
            }
            index = self.plan_index()
            bindings = {row.identity(target): row for target, row in self.obligations()}
            reviewed = set()
            for position, review in enumerate(self.reviews):
                owner = f"reviews[{position}] {review.subject} / {review.pair}"
                key = review.subject, review.pair
                if review.pair not in pairs or key in reviewed:
                    raise ValueError(f"{owner}: 未知或重复的知识库配对")
                reviewed.add(key)
                if review.decision == "unknown":
                    require(owner, review.sources, self.sources)
                else:
                    require_basis(owner, review.sources)
                if review.issue:
                    require(owner, [review.issue], self.issues)
                for index_in_review, link in enumerate(review.plans):
                    location = f'reviews[{position}].plans[{index_in_review}]'
                    if not link.matches(index):
                        raise ValueError(f"{location} {review.subject} / {link.check}: 场景、检查方法和每项覆盖要求必须来自同一目标的同一项关联")
                    self.check_candidate_link(review, link, bindings[link.identity(link.target)], location)
        self.check_scenario_reviews(require)
        for index, exclusion in enumerate(self.scope_exclusions):
            owner = f"scope_exclusions[{index}]"
            require(owner, exclusion.sources, self.sources)
            if set(exclusion.ports) & covered:
                raise ValueError(
                    f"{owner}: 端口已关联行为、OPEN 或已排除，不能重复排除"
                )
            require(owner, exclusion.ports, self.ports)
            covered.update(exclusion.ports)
        if self.ports.keys() - covered:
            raise ValueError(
                f"端口未关联行为、OPEN 或说明排除原因：{sorted(self.ports.keys() - covered)[:10]}"
            )
        unmapped = {
            key for key, source in self.sources.items() if source.normative
        } - self.accounted_sources()
        if unmapped:
            raise ValueError(
                f"规格或标准未关联行为、OPEN 或排除理由：{sorted(unmapped)[:5]}"
            )
        for collection in (
            self.sources.keys(),
            self.scenarios.keys(),
            checks,
            {key for key, slot in slots.items() if slot.policy == "cover"},
            self.issues.keys(),
        ):
            unused = collection - used
            if unused:
                raise ValueError(f"未引用：{', '.join(sorted(unused))}")
        return self


def draft_model(
    *, module: str, config: str, parameters: dict[str, int], generation_status: str,
    baseline: str, rtl_sha256: str, rtl_path: str, port_shapes: dict[str, str],
) -> dict:
    """Seed an editable record; empty descriptions and evidence are deliberately not publishable."""
    return {
        "version": MODEL_VERSION,
        "module": module,
        "config": config,
        "parameters": parameters,
        "generation_status": generation_status,
        "baseline": baseline,
        "rtl_sha256": rtl_sha256,
        "overview": "",
        "terms": {},
        "features": {},
        "connections": {},
        "clock_reset": "",
        "ports": {
            name: {"shape": shape, "group": "", "domain": "", "description": ""}
            for name, shape in port_shapes.items()
        },
        "sources": {
            "SRC-RTL": {
                "kind": "implementation",
                "path": rtl_path,
                "sha256": rtl_sha256,
                "ranges": [[1, 1]],
                "basis": "",
            }
        },
        "scope_exclusions": [],
        "csr_views": {},
        "csr_exclusions": [],
        "behaviors": {},
        "scenarios": {},
        "scenario_reviews": [],
        "coverpoints": {},
        "crosses": {},
        "testpoints": {},
        "issues": {},
        "reviews": [],
    }


def parse_model(
    raw: str, *, source_aliases: dict[str, str] | None = None
) -> VerificationModel:
    """Validate offline structure; publication additionally rechecks the live evidence."""
    data = load_yaml_record(raw)
    if type(data.get("version")) is not int or data["version"] != MODEL_VERSION:
        raise ValueError(
            f"DVSpec 需要 version 为整数 {MODEL_VERSION}，按 Model/README.md 填写 FEAT 功能、行为归属和 scenario_reviews"
        )
    return VerificationModel.model_validate(
        data, context={"source_aliases": source_aliases or {}}
    )

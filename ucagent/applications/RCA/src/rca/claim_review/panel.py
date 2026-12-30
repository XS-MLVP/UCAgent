"""Instructions and schema for independent, per-layer opinions on a frozen packet.

Panel answers are observations about a claim. Neither a panel majority nor this
schema can authorize promotion to a signed physical finding.
"""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from typing_extensions import Annotated

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Layers(BaseModel):
    """Orthogonal answers. Missing intent and an unobserved route are not negative evidence."""

    model_config = ConfigDict(extra='forbid', strict=True)
    intent: Literal['deviates', 'consistent', 'not_evidenced', 'unresolved']
    intent_basis: Text
    path: Literal['consistent', 'contradicted', 'unverified']
    path_basis: Text
    condition: Text
    layer_refs: list[Text] = Field(max_length=12)


GUIDANCE = """
测试判据错误只覆盖具体断言。逐项保留其他未决义务和已见机制，不能以整节测试问题关闭它们。对同一事务的控制与载荷分别沿驱动追溯采样事件，检查使能、停顿和旁路。若来源周期可能不同，分别核对单脉冲及连续不同载荷，说明何时真正消费，单凭寄存器级数差异不能确认违例。
若材料含 required_samples，另附 observations 数组，覆盖登记的每个位置。每个节点仅列一次，含 node、signature（run_signature）、wave_sha256、clock、samples。每个采样含 cycle、phase（before 或 settled）、pin 和非负整数 value。按原波形读取，缺失或未知不得补零。判断接口编码或输入合法性时，应分别引用实际生产端赋值与接收端采样。只有测试驱动或接收端实现时，保留接口证据缺口。
分层审查。原有 verdict、contract 和 mechanism 仅评估提出的单元级主张。先确定可证伪的具体单元义务，再判断触发及首错。只用适用的独立条款确认原指控。不得因整机可达性不足就否定已证实的单元问题，不得用单元刺激推定真实整机路径。若结论包含多个条件（如时序边界与无关事务隔离），分别说明各自的支持范围，不能把其中一个成立推广到其他条件。
另加一个 layers 对象，严格包含如下 6 个字段。每个枚举只能给出一个值。
intent 为 deviates/consistent/not_evidenced/unresolved，说明同版本设计意图是否被违背、符合、没有独立声明或相互冲突。intent_basis 写明确的修复前设计声明和独立版本澄清及其适用范围，缺少就说明缺口。实现逻辑、补丁标题、测试要求不能单独代替意图。书面合同空白与可证的设计偏差可同时成立。
path 为 consistent/contradicted/unverified，只检查这个具体现场与上游驱动和下游消费条件的相容性。path_basis 说明实际传递链、被消费的时刻以及支持或反对的信号取值。仅有单元仿真不能声称系统现场已验证。
condition 写出这次首错的必要条件和反例。layer_refs 为这些独立判断使用的准确行标识字符串数组（无可用行则空）。各层引用只能使用给定来源。遇到空白行、截断内容或没有可用条款时保留未知，禁止猜测编号。所有原有引用字段仍按原定义填写。
"""

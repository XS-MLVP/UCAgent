"""Read and validate maintained ToffeeUT specification contracts."""

from pathlib import Path
import re
from urllib.parse import urlsplit

import yaml

from .layout import project_layout
from .paths import cached_digest, local_path
from .spec_sources import InputChanged, confirmed_source_documents


REVIEW_TEXT_FIELDS = ('observation', 'source', 'next_action')
REVIEW_KEYS_WITH_RUN = frozenset((*REVIEW_TEXT_FIELDS, 'run'))


class ContractLoader(yaml.SafeLoader):
    """Reject duplicate mapping keys rather than silently changing a maintained contract."""

    def construct_mapping(self, node, deep=False):
        """Read one safe mapping only when all keys have an unambiguous definition."""
        result = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in result:
                raise ValueError("契约的映射必须使用不重复的字符串键，当前出现重复键或非字符串键；"
                                 "重复键会静默覆盖前一个取值，使维护中的契约含义改变。")
            result[key] = self.construct_object(value_node, deep=deep)
        return result


def read_spec(path, kind, dut=None, *, required=True):
    """Read the single typed YAML block embedded in a maintained Markdown document."""
    blocks = []
    for body in re.findall(r"^```yaml\s*\n(.*?)^```\s*$", Path(path).read_text(), re.M | re.S):
        value = yaml.load(body, Loader=ContractLoader)
        if isinstance(value, dict) and value.get("kind") == kind and (dut is None or value.get("dut") == dut):
            blocks.append(value)
    if not blocks and not required:
        return None
    if len(blocks) != 1:
        raise ValueError(f"{path} 必须恰好有一个 kind 为 {kind} 的 YAML 代码块，当前找到 {len(blocks)} 个；"
                         "缺少或重复会让契约来源不唯一，无法确定应以哪一段为准。")
    return blocks[0]


def contracts(workspace, dut, project):
    """Validate requirement/scenario identities and require reasons for excluded work."""
    layout = project_layout(workspace, dut, project)
    root = layout["root"]
    path = local_path(workspace, (Path(project) / layout["design_spec"]).as_posix())
    if "<!-- toffee-ut:unfilled -->" in path.read_text():
        raise ValueError("设计契约仍是未填充的骨架（<!-- toffee-ut:unfilled -->），要求与依据尚未确定；"
                         "带着骨架继续会让后续阶段按空内容验收，请完成设计契约正文并删除骨架标记。")
    design = read_spec(path, "design", dut)
    if not isinstance(design.get("requirements"), list) or not design["requirements"]:
        raise ValueError(f"设计规格必须写明 DUT 为 {dut}，并包含至少一条 requirements，当前不符合；"
                         "没有可核对的 DUT 和要求，后续分组、检查点和用例都无法建立。")
    requirements = {}
    confirmed_sources = None
    for row in design["requirements"]:
        if not isinstance(row, dict):
            raise ValueError("requirements 中有条目不是对象，无法按字段核对要求；请把每条要求写成带字段的对象。")
        for field in ("id", "statement", "precondition", "observation", "timing", "source", "basis"):
            if not isinstance(row.get(field), str) or not row[field].strip():
                raise ValueError(f"要求缺少非空字段 {field}（编号 {row.get('id')!r}）；"
                                 "字段缺失时无法确定行为前提、观察结果、时序或依据。")
        if row["id"] in requirements or row["basis"] not in {"confirmed", "inferred", "open"}:
            raise ValueError(f"要求 {row['id']} 的编号重复，或 basis 不是 confirmed/inferred/open；"
                             "编号重复会让引用指向不明，非法依据无法说明可信程度。")
        if row["basis"] != "open":
            url = urlsplit(row["source"])
            if url.scheme:
                if url.scheme not in {"http", "https"} or not url.netloc:
                    raise ValueError(f"要求 {row['id']} 的 source 既不是 HTTP(S) 地址，也不是工作区内的相对文件路径；"
                                     "这样无法定位它的独立依据。")
                if row["basis"] == "confirmed":
                    raise ValueError(f"已确认要求 {row['id']} 用了 HTTP(S) 地址作为来源；网址会在后续变化，"
                                     "不能作为启动时已抓取且未改动的独立依据，请改为启动时提供的输入文件，"
                                     "或把该要求改为 inferred/open 并写明 next_action。")
            else:
                source = local_path(workspace, row["source"].split("#", 1)[0])
                if not source.is_file():
                    raise ValueError(f"要求 {row['id']} 的来源文件不存在：{row['source']}；"
                                     "找不到依据就无法核对要求是否成立。")
                resolved_source = source.resolve()
                if row["basis"] == "confirmed" and (resolved_source == path.resolve() or any(
                        candidate.suffix.lower() in {".v", ".sv", ".vh", ".svh", ".scala", ".fir"}
                        for candidate in (source, resolved_source))):
                    raise ValueError(f"已确认要求 {row['id']} 的来源是它自己的契约或 RTL 文件；"
                                     "用被验证对象自身或本轮文档作依据属于循环论证，不能独立确认要求。")
                if row["basis"] == "confirmed":
                    if confirmed_sources is None:
                        confirmed_sources = confirmed_source_documents(workspace, dut, project)
                    relative = resolved_source.relative_to(Path(workspace).resolve()).as_posix()
                    if relative not in confirmed_sources:
                        raise ValueError(f"已确认要求 {row['id']} 的来源 {row['source']} 不是启动时抓取且此后"
                                         "未改动的独立文件；来源变化后，原有确认无法继续证明这条要求，"
                                         "请负责人提供启动时的原始来源，或把该要求改为 inferred/open 并写明 next_action。")
                    current = cached_digest(resolved_source)
                    if confirmed_sources[relative] != current:
                        raise InputChanged(relative, confirmed_sources[relative], current, document=True)
        if row["basis"] != "confirmed" and (not isinstance(row.get("next_action"), str) or not row["next_action"].strip()):
            raise ValueError(f"未确认要求 {row['id']} 缺少 next_action；"
                             "没有下一步说明，无法知道该要求还缺什么依据、由谁确认。")
        requirements[row["id"]] = row
    return root, requirements


def verification_plan(root, dut, requirements):
    """Validate scenario obligations without mistaking planned tags for executed coverage."""
    layout = project_layout(root, dut, ".")
    plan = read_spec(root / layout["verification_spec"], "verification", dut)
    if not isinstance(plan.get("scenarios"), list) or not plan["scenarios"]:
        raise ValueError(f"验证规格必须写明 DUT 为 {dut}，并包含至少一条 scenarios，当前不符合；"
                         "没有可核对的场景，后续无法判断哪些必测情况已被安排。")
    scenarios = {}
    for row in plan["scenarios"]:
        if not isinstance(row, dict):
            raise ValueError("scenarios 中有条目不是对象，无法按字段核对场景；请把每个场景写成带字段的对象。")
        for field in ("id", "requirement", "stimulus", "expected", "oracle", "completion", "status"):
            if not isinstance(row.get(field), str) or not row[field].strip():
                raise ValueError(f"场景缺少非空字段 {field}（编号 {row.get('id')!r}）；"
                                 "字段缺失时无法确定激励、预期、判据或完成条件。")
        if row["id"] in scenarios or row["requirement"] not in requirements:
            raise ValueError(f"场景 {row['id']} 的编号重复，或它引用的要求 {row['requirement']} 不在设计契约中；"
                             "这样该场景无法对应到一条已声明的要求。")
        if row["status"] not in {"active", "deferred", "out-of-domain"}:
            raise ValueError(f"场景 {row['id']} 的状态 {row['status']!r} 无效，只能是 active、deferred 或 "
                             "out-of-domain。")
        if row["status"] != "active" and (not isinstance(row.get("reason"), str) or not row["reason"].strip()):
            raise ValueError(f"场景 {row['id']} 的状态为 {row['status']}，但没有 reason；"
                             "没有理由就无法判断它是暂缓还是超出范围。")
        scenarios[row["id"]] = row
    missing = set(requirements) - {row["requirement"] for row in scenarios.values()}
    if missing:
        raise ValueError(f"以下要求没有场景，也没有明确的范围处置：{sorted(missing)[:12]}；"
                         "未承接的要求不会被任何场景验证。")
    if not any(row["status"] == "active" for row in scenarios.values()):
        raise ValueError("没有任何 active 场景，本轮没有可执行的必测内容；"
                         "请至少把一条适用场景设为 active，并写明其激励、预期和判据。")
    return scenarios

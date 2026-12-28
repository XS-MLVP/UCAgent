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


def matrix_cells(root, dut, scenarios, design):
    """Resolve each stable matrix ID to one FG/FC/CK path, never by parsing a scenario name."""
    layout = project_layout(root, dut, '.')
    plan = read_spec(root / layout['verification_spec'], 'verification', dut)
    groups, points, group_ids = {}, {}, set()
    for group in design.get('behavior_groups', []):
        if (not isinstance(group['id'], str) or not group['id'].strip() or group['id'] in group_ids
                or not isinstance(group['requirements'], list) or not group['requirements']):
            raise ValueError('behavior_groups 需使用唯一的非空 FG 标识，并列出所属 FC。')
        group_ids.add(group['id'])
        for key in group['requirements']:
            if key in groups:
                raise ValueError(f'behavior_groups: 功能点 {key} 只能归属一个 FG。')
            groups[key] = group['id']
    for point in design.get('checkpoints', []):
        if point['id'] in points or point['requirement'] not in groups:
            raise ValueError(f'checkpoints: {point["id"]} 重复或缺少 FG / FC 归属。')
        points[point['id']] = point['requirement']

    rows = plan.get('behavior_matrix')
    if not isinstance(rows, list) or not rows:
        raise ValueError('behavior_matrix 必须是非空列表。')
    cells, seen = {}, set()
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict) or any(not isinstance(row.get(k), str) or not row[k].strip()
                                            for k in ('id', 'scenario', 'checkpoint', 'outcome', 'status')):
            raise ValueError(f'behavior_matrix 第 {index} 行需填写 id、scenario、checkpoint、outcome、status。')
        key, scenario, point, status = (row[k] for k in ('id', 'scenario', 'checkpoint', 'status'))
        if scenario not in scenarios or points.get(point) != scenarios[scenario]['requirement']:
            raise ValueError(f'{key}: {scenario} 与 {point} 必须已声明且属于同一 FC。')
        identity = (scenario, point, row['outcome'])
        if key in cells or identity in seen:
            raise ValueError(f'{key}: 矩阵 id 或同一场景、检查点下的 outcome 重复。')
        if status not in {'planned', 'gap', 'na', 'out-of-domain'} or (
                status == 'planned' and scenarios[scenario]['status'] != 'active'):
            raise ValueError(f'{key}: planned 仅用于 active 场景，其余处置为 gap / na / out-of-domain。')
        if status != 'planned' and not (isinstance(row.get('reason'), str) and row['reason'].strip()):
            raise ValueError(f'{key}: {status} 需要非空 reason。')
        cells[key] = {**row, 'group': groups[points[point]], 'requirement': points[point]}
        seen.add(identity)
    missing = (set(scenarios) - {r['scenario'] for r in rows}) | (set(points) - {r['checkpoint'] for r in rows})
    if missing:
        raise ValueError(f'behavior_matrix 缺少场景或 CK 的处置：{sorted(missing)[:12]}。')
    active = {name for name, row in scenarios.items() if row['status'] == 'active'}
    unplanned = active - {row['scenario'] for row in rows if row['status'] in ('planned', 'gap')}
    if unplanned:
        raise ValueError(f'active 场景需要 planned 单元或明确的 gap：{sorted(unplanned)[:12]}。')
    return cells


def coverage_targets(cells, requirements):
    """Only planned behavior with an independent basis requires a measured coverage link."""
    return {row['checkpoint'] for row in cells.values()
            if row['status'] == 'planned' and requirements[row['requirement']]['basis'] == 'confirmed'}


def compared_cells(cells, case):
    """Accept only call-phase comparisons for the node's own planned obligations."""
    call = case['phases'].get('call', {})
    if (case['selftest'] or case['status'] not in {'PASS', 'FAIL', 'UNCERTAIN'}
            or call.get('outcome') not in ('passed', 'failed')):
        return {}
    results = call.get('comparisons', {})
    if not isinstance(results, dict):
        raise ValueError('call.comparisons 必须是按矩阵 id 记录的比较结果。')
    for key, result in results.items():
        row = cells.get(key)
        if not row or row['status'] != 'planned' or row['scenario'] not in case['scenarios']:
            raise ValueError(f'ut_check({key!r}) 必须对应本节点 scenario 下的 planned 单元。')
        if result != 'PASS' and not (result == 'FAIL' and call['outcome'] == 'failed' and case['status'] == 'FAIL'):
            raise ValueError(f'ut_check({key!r}) 比较结果与 call 不符；功能比较失败必须保留 FAIL。')
    return results

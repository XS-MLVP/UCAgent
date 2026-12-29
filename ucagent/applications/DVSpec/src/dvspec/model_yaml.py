"""Read and write DVSpec YAML with unambiguous field locations."""

import re

import yaml


class _RecordLoader(yaml.SafeLoader):
    def compose_node(self, parent, index):
        event = self.peek_event()
        if event.anchor is not None or event.tag is not None:
            raise ValueError(f"YAML 第 {event.start_mark.line + 1} 行：请直接填写字段值，不使用锚点、别名或显式标签")
        return super().compose_node(parent, index)


def load_yaml_record(raw: str, *, key_lines: dict[tuple, int] | None = None) -> dict:
    """Read a block mapping and optionally locate its keys by path, including list indices."""
    loader = None

    def read(node, path):
        if isinstance(node, yaml.MappingNode):
            result = {}
            for key, value in node.value:
                line = key.start_mark.line + 1
                if key.tag != 'tag:yaml.org,2002:str':
                    raise ValueError(f"YAML 第 {line} 行：键必须是字符串，请加引号；不支持合并键")
                name = key.value
                if '\ufffd' in name:
                    raise ValueError(f'YAML 第 {line} 行：键含 Unicode 替换字符 U+FFFD，请从原文恢复')
                if name in result:
                    raise ValueError(f"重复的 YAML 键：{name}（第 {line} 行）")
                location = (*path, name)
                if key_lines is not None:
                    key_lines[location] = line
                result[name] = read(value, location)
            return result
        if isinstance(node, yaml.SequenceNode):
            return [read(item, (*path, index)) for index, item in enumerate(node.value)]
        if '\ufffd' in node.value:
            field = '.'.join(map(str, path))
            raise ValueError(f'YAML 第 {node.start_mark.line + 1} 行 {field}：文本含 Unicode 替换字符 U+FFFD，请从原文恢复')
        if node.tag == 'tag:yaml.org,2002:int' and re.fullmatch(r'-?(0|[1-9][0-9]*)', node.value):
            return int(node.value)
        if node.tag not in {'tag:yaml.org,2002:str', 'tag:yaml.org,2002:null'}:
            field = '.'.join(map(str, path))
            raise ValueError(
                f"YAML 第 {node.start_mark.line + 1} 行 {field}：只允许文本、十进制整数和 null，文本请加引号"
            )
        return loader.construct_object(node)

    try:
        loader = _RecordLoader(raw)
        root = loader.get_single_node()
        if not isinstance(root, yaml.MappingNode) or root.flow_style:
            raise ValueError("YAML 根节点必须是块映射，请按字段分行填写")
        return read(root, ())
    except yaml.YAMLError as exc:
        mark = getattr(exc, 'problem_mark', None)
        where = f" 第 {mark.line + 1} 行，第 {mark.column + 1} 列" if mark else ''
        raise ValueError(f"YAML{where} 格式错误：{getattr(exc, 'problem', '请检查缩进和引号')}") from exc
    except RecursionError as exc:
        raise ValueError("YAML 嵌套过深，请检查层级与缩进") from exc
    finally:
        if loader is not None:
            loader.dispose()


class _ModelDumper(yaml.SafeDumper):
    def ignore_aliases(self, data):
        return True

    def increase_indent(self, flow=False, indentless=False):
        return super().increase_indent(flow, False)

    def represent_sequence(self, tag, sequence, flow_style=None):
        compact = all(isinstance(item, (str, int)) for item in sequence) and len(str(sequence)) <= 96
        return super().represent_sequence(tag, sequence, flow_style=compact)


def dump_model(data: dict) -> str:
    """Serialize a DVSpec draft or complete record without references between fields."""
    return yaml.dump(
        data, Dumper=_ModelDumper, allow_unicode=True, sort_keys=False,
        default_flow_style=False, width=4096,
    )

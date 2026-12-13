"""Read the optional, read-only DUT interface contract and bind it to RTL evidence."""

import hashlib
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from typing_extensions import TypedDict

from .sv_frontend import port_shape


class DefinitionError(ValueError):
    def __init__(self, module: str, problem: str):
        self.artifact = definition_path(module)
        super().__init__(f'{self.artifact}: {problem}')


def plain_text(value: str) -> str:
    if not value or value != ' '.join(value.split()) or any(char in value for char in ('`', '\\', '<!--', '**')):
        raise ValueError('use nonempty, single-line plain text with single spaces, without Markdown markup')
    return value


Text = Annotated[str, Field(max_length=1024), AfterValidator(plain_text)]


class ContractObject(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')


class SignalAttributes(TypedDict, total=False):
    __pydantic_config__ = ConfigDict(strict=True, extra='forbid')

    active_state: Literal['high', 'low', 'not_applicable']
    synchronous_to: Text
    registered: Literal['yes', 'no', 'not_applicable']
    exists_when: Text
    power_domain: Text


Attributes = Annotated[SignalAttributes, Field(min_length=1)]
ATTRIBUTE_VALUES = TypeAdapter(Attributes)


class Signal(ContractObject):
    name: Text
    shape: Annotated[str, Field(pattern=r'^(I|O|IO)/[1-9][0-9]*(\[-?[0-9]+:-?[0-9]+\])*$')]
    role: Text
    attributes: Attributes = Field(default_factory=dict)


class Interface(ContractObject):
    name: Text
    purpose: Text | None = None
    peer: Text
    clock: Text
    reset: Text
    rules: Annotated[list[Text], Field(min_length=1)]
    ports: Annotated[list[Signal], Field(min_length=1)]


class Standard(Interface):
    kind: Literal['standard']
    protocol: Text
    version: Text

    @property
    def protocol_label(self) -> str:
        return f'{self.protocol} ({self.version})'


class Custom(Interface):
    kind: Literal['custom']

    @property
    def protocol_label(self) -> str:
        return '自定义'


class InterfaceDefinition(ContractObject):
    module: str
    interfaces: Annotated[list[Annotated[Standard | Custom, Field(discriminator='kind')]], Field(min_length=1)]

    def signal_attributes(self) -> Iterator[tuple[str, str, str, str]]:
        for interface in self.interfaces:
            for port in interface.ports:
                for key, value in port.attributes.items():
                    yield interface.name, port.name, key, value

    def check_ports(self, ports: list[dict]) -> None:
        actual = {port['name']: port_shape(port) for port in ports}
        for interface in self.interfaces:
            for signal in interface.ports:
                if actual.get(signal.name) != signal.shape:
                    raise DefinitionError(self.module, f'{interface.name}/{signal.name}: defined {signal.shape}, '
                                          f'RTL {actual.get(signal.name, "port missing")}; confirm the module/configuration')


def definition_path(module: str) -> str:
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', module):
        raise ValueError('interface definition requires an exact module identifier')
    return f'inputs/{module}.interfaces.json'


def unique_object(pairs: list[tuple]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'duplicate JSON key {key!r}')
        result[key] = value
    return result


def load_definition(root: Path, module: str) -> tuple[InterfaceDefinition | None, dict]:
    relative = definition_path(module)
    path = root / relative
    if path.parent.is_symlink() or path.is_symlink():
        raise DefinitionError(module, 'use a regular workspace input, not a symbolic link')
    if not path.exists():
        return None, {}
    if not path.is_file():
        raise DefinitionError(module, 'expected a regular UTF-8 JSON file')
    data = path.read_bytes()
    try:
        definition = InterfaceDefinition.model_validate(json.loads(data.decode('utf-8'), object_pairs_hook=unique_object))
        if definition.module != module:
            raise ValueError(f'expected module {module}, found {definition.module}')
        names, signals = set(), set()
        for interface in definition.interfaces:
            if interface.name in names or len(set(interface.rules)) != len(interface.rules):
                raise ValueError(f'{interface.name}: duplicate interface name or rule')
            names.add(interface.name)
            for port in interface.ports:
                if port.name in signals:
                    raise ValueError(f'{interface.name}/{port.name}: port may belong to only one interface')
                signals.add(port.name)
    except ValidationError as exc:
        error = exc.errors(include_input=False, include_url=False)[0]
        field = '.'.join(map(str, error['loc']))
        raise DefinitionError(module, f'{field}: {error["msg"]}') from exc
    except ValueError as exc:
        raise DefinitionError(module, str(exc)) from exc
    return definition, {'interface_definition': {'path': relative, 'sha256': hashlib.sha256(data).hexdigest()}}


def verified_definition(root: Path, module: str, manifest: dict) -> InterfaceDefinition | None:
    definition, binding = load_definition(root, module)
    if {key: manifest[key] for key in manifest.keys() & {'interface_definition'}} != binding:
        raise DefinitionError(module, 'interface definition added, changed or removed since evidence capture; '
                              'restore the original input or regenerate in an empty output directory')
    return definition


def contract_cells(interface: Standard | Custom, rule: str) -> list[str]:
    return [interface.name, interface.kind, interface.protocol_label, interface.peer, interface.clock, interface.reset, rule]


def markdown_cell(value: str) -> str:
    return '`' + value.replace('|', r'\|') + '`'


def check_signal_attributes(definition, tables, port_map, rtl_ids, gaps, fail):
    """Bind each attribute to a mapped port, its declared origin and a review finding."""
    declared = {(port, key): value for _, port, key, value in definition.signal_attributes()} if definition else {}
    seen = set()
    if len(tables) > 1:
        fail('SIGNAL_ATTRIBUTE', 'Merge the signal attribute rows into one Signal Descriptions table', tables[1]['line'])
    for table in tables:
        if not table['rows']:
            fail('SIGNAL_ATTRIBUTE', 'Fill the signal attribute table or remove it when there are no attributes', table['line'])
        for row in table['rows']:
            group, port, attribute, value, origin, finding = row['cells']
            key = (port, attribute)
            label = f'{port}.{attribute}'
            if row['raw_count'] != 6 or port not in port_map or group != port_map[port]['cells'][1] or key in seen:
                fail('SIGNAL_ATTRIBUTE', f'{label}: use one six-column row with the mapped port and its logical interface', row['line'])
                continue
            seen.add(key)
            if key in declared:
                if value != declared[key] or origin != '用户定义':
                    fail('SIGNAL_ATTRIBUTE', f'{label}: restore the user value and origin from ports.md', row['line'])
            else:
                try:
                    ATTRIBUTE_VALUES.validate_python({attribute: value})
                except ValidationError:
                    fail('SIGNAL_ATTRIBUTE', f'{label}: use a documented attribute name and value from guide_doc/interface_definition.md', row['line'])
                if origin != 'RTL':
                    fail('SIGNAL_ATTRIBUTE', f'{label}: cite RTL as the origin of an independently observed attribute', row['line'])
            ref, _, observation = finding.partition('：')
            gap = gaps.get(ref, '')
            tracked = key in declared and re.search(rf'(?<![\w.$]){re.escape(label)}(?![\w$])', gap, re.ASCII)
            if not observation.strip() or not (ref in rtl_ids or tracked):
                action = 'cite an implementation E-* followed by ： and a concrete observation'
                if key in declared:
                    action += f', or track the discrepancy in an active OPEN-* naming {label}'
                fail('SIGNAL_ATTRIBUTE_FINDING', f'{label}: {action}', row['line'])
    for port, attribute in sorted(declared.keys() - seen):
        fail('SIGNAL_ATTRIBUTE', f'{port}.{attribute}: restore the missing Signal Descriptions row from ports.md', port_map.get(port, {}).get('line', 1))


def check_document_interfaces(definition, rows, contract_tables, attribute_tables, rtl_ids, fail):
    """Check exact Signal Descriptions mappings and account for each supplied rule once."""
    port_map = {row['cells'][6]: row for row in rows['ports']}
    gaps = {row['cells'][0]: row['cells'][1] for row in rows['open'] if row['cells'][4] in {'Open', 'Deferred'}}
    check_signal_attributes(definition, attribute_tables, port_map, rtl_ids, gaps, fail)
    if not definition:
        if contract_tables:
            fail('INTERFACE_DEFINITION', 'No user interface definition was supplied; remove the user requirements table')
        return
    logical = {row['cells'][0]: row for row in rows['interfaces']}
    expected = {}
    for interface in definition.interfaces:
        owner = logical.get(interface.name)
        if not owner or owner['cells'][2] not in {f'{interface.peer} / DUT', f'DUT / {interface.peer}'}:
            fail('INTERFACE_PEER', f'{interface.name}: use the defined peer {interface.peer!r} and DUT in the producer / consumer cell',
                 owner['line'] if owner else 1)
        if interface.purpose is not None and (not owner or owner['cells'][1] != interface.purpose):
            fail('INTERFACE_PURPOSE', f'{interface.name}: copy its declared purpose into the 接口用途 cell in 数据与控制通路',
                 owner['line'] if owner else 1)
        for port in interface.ports:
            row = port_map.get(port.name)
            fields = [interface.name, port.role, f'{interface.protocol_label} / {interface.peer}']
            if not row or [row['cells'][index] for index in (1, 2, 7)] != fields:
                fail('INTERFACE_PORT', f'{port.name}: restore the defined interface, signal role and protocol/peer from ports.md',
                     row['line'] if row else 1)
        for rule in interface.rules:
            expected[interface.name, rule] = contract_cells(interface, rule)
    if len(contract_tables) != 1:
        fail('INTERFACE_DEFINITION', 'Signal Descriptions needs exactly one user requirements table; use the table from ports.md')
        return
    table = contract_tables[0]
    for row in table['rows']:
        cells = row['cells']
        key = (cells[0], cells[6])
        if row['raw_count'] != 8 or expected.pop(key, None) != cells[:7]:
            fail('INTERFACE_REQUIREMENT', f'{key[0]}: duplicate, extra or altered definition; restore the row from ports.md', row['line'])
        ref, _, finding = cells[7].partition('：')
        if not finding.strip() or not (ref in rtl_ids or ref in gaps and key[0] in gaps[ref]):
            fail('INTERFACE_FINDING', f'{key[0]}: cite an implementation E-* or active OPEN-* naming this interface in its problem, followed by ： and the finding', row['line'])
    for name, rule in expected:
        fail('INTERFACE_REQUIREMENT', f'{name}: missing user requirement {rule!r}; restore its row from ports.md', table['line'])

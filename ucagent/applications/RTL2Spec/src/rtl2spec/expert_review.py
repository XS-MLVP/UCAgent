"""Publish an offline expert review ZIP from the exact accepted artifacts."""

import hashlib
import json
import os
import re
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote
from zipfile import ZIP_DEFLATED, ZipFile

from ._standard import DESIGN_TEMPLATE
from .contracts import analysis_evidence_files, source_locations
from .documents import diagram_paths, markdown_tokens
from .evidence import digest, read_json, receipt
from .figures import atlas
from .generic_evidence import GENERIC_SCHEMA_VERSION
from . import specifications


def offline_reference() -> dict[str, bytes]:
    """Include the field definitions without links to examples outside the review archive."""
    spec = DESIGN_TEMPLATE.parents[1]
    names = ('Extensions/delivery.md', 'Model/README.md', 'Model/schema.yaml',
             'Traceability/README.md', 'Extensions/verification_bindings.json')
    destinations = {(spec / item).resolve() for item in names}
    files = {}
    for name in names:
        path = spec / name
        content = path.read_bytes()
        if path.suffix == '.md':
            def local_link(match, parent=path.parent):
                target = match[2].split('#')[0]
                if not target or (parent / target).resolve() in destinations:
                    return match[0]
                return match[1]

            content = re.sub(r'\[([^\]\n]+)\]\(([^)\n]+)\)', local_link, content.decode()).encode()
        files['DVSpec/' + name] = content
    return files


def bundle_name(module: str) -> str:
    """Return the single distributable artifact name for the selected DUT."""
    return f"{module}_ExpertReview.zip"


def workspace_file(root: Path, relative: str) -> Path:
    """Keep archive members portable, workspace-relative and free of symlink redirects."""
    path = Path(relative)
    if (path.is_absolute() or not path.parts or '..' in path.parts
            or path.parts[0].casefold() in {'readme.md', 'sha256sums'}
            or any(char in '\\:' or ord(char) < 32 for char in relative)):
        raise ValueError(f"Unsafe expert review path: {relative!r}")
    target = root / path
    if target.resolve() != target or (target.exists() and not target.is_file()):
        raise ValueError(f"Expert review requires a regular file without symlinks: {relative}")
    return target


def source_files(root: Path, module: str, output_dir: str, manifest: dict) -> dict[str, str]:
    """Select only referenced HDL and license files, not the entire input inventory."""
    generic = manifest['schema_version'] == GENERIC_SCHEMA_VERSION
    project = Path('inputs') / module if generic else Path('third_party/XiangShan')
    extensions = {'.v', '.sv', '.vh', '.svh'} if generic else {'.scala'}
    names = {item['path'] for item in manifest['related_sources']}
    if generic:
        names.add(manifest['rtl_source'])
        mapping = workspace_file(root, f'{output_dir}/evidence/source_map.json')
        names.update(row['path'] for row in json.loads(mapping.read_bytes()))
        baseline = {item['path']: item['sha256'] for item in manifest['source_state']['files']}
    for suffix in ('design_document_zh', 'verification_plan_zh', 'document_quality_review'):
        doc = workspace_file(root, f'{output_dir}/{module}_{suffix}.md')
        cells = {token.content for token in markdown_tokens(doc.read_text(encoding='utf-8'))
                 if token.type == 'inline' and any(ext in token.content.lower() for ext in extensions)}
        for cell in cells:
            names.update(path for path, _, _ in source_locations(cell, doc, root))
    selected = {Path(name).as_posix() for name in names if Path(name).is_relative_to(project)
                and Path(name).suffix.lower() in extensions}
    for filename in ('LICENSE', 'LICENSE.md', 'LICENSE.txt', 'NOTICE', 'NOTICE.md', 'NOTICE.txt'):
        relative = (project / filename).as_posix()
        if (root / relative).is_file():
            selected.add(relative)
    hashes = {}
    for name in sorted(selected):
        if any(part.startswith('.') for part in Path(name).relative_to(project).parts):
            raise ValueError(f'Expert review source is in a hidden path: {name}')
        workspace_file(root, name)
        if generic:
            hashes[name] = baseline[name]
        else:
            relative = Path(name).relative_to(project).as_posix()
            data = subprocess.check_output(['git', '-C', root / project, 'show',
                                            f"{manifest['xiangshan_commit']}:{relative}"], timeout=30)
            hashes[name] = hashlib.sha256(data).hexdigest()
    return hashes


def reading_guide(module: str, output_dir: str, record: dict, manifest: dict, review: dict,
                  packaged_sources: set[str] | None = None) -> bytes:
    """Index the actual module baseline and review items without inventing functional claims."""
    folder = quote(output_dir, safe='/')
    baseline = manifest.get('xiangshan_commit') or manifest['source_baseline']
    behaviors = '、'.join(f"`{item['id']}`" for item in review['behaviors'])
    limitation = '生成不完整，请先核对 OPEN-GENERATION-PARTIAL。' if manifest['generation_status'] == 'partial' else ''
    definition = manifest.get('interface_definition')
    interface_note = f" 对照[用户接口定义]({quote(definition['path'])})复核端口明细的接口规则和逐信号属性，优先确认缺少实现依据的开放项。" if definition else ''
    analysis_note = ''
    if 'fmagent_handoff' in manifest:
        evidence = f'{folder}/evidence'
        extras = [f'\n[模块层次与 Scala 映射]({evidence}/{manifest["fmagent_handoff"]})及[端口摘要]({evidence}/{manifest["fmagent_ports_summary"]})记录了本次分析的输入。']
        for item in manifest['modules']:
            name = item['rtl_name']
            path = item['scala']['path']
            if path and path not in (packaged_sources or set()):
                extras.append(f'- [{name} RTL]({evidence}/{item["rtl_source"]})对应香山提交 `{baseline}` 的 `{path}`。该 Scala 源码用于定位模块声明与生成上下文，可从该提交查阅。')
        analysis_note = '\n'.join(extras) + '\n'
    if 'csr_sha256' in manifest:
        analysis_note += f'\n对照 [CSR 译码和读回证据]({folder}/evidence/{module}.csr.sv) 复核编号、字段、别名与排除理由。\n'
    return f"""
# {module} 专家评审包

配置：`{record['config']}`；源码基线：`{baseline}`；RTL 状态：`{manifest['generation_status']}`；端口数：{manifest['port_count']}。{limitation}

本次复核行为：{behaviors}。

1. 先读[设计文档]({folder}/{module}_design_document_zh.md)，沿一笔请求核对组件分工、接口交接和时序。接线时按正文链接查附录的端口明细。待补图中的虚线只表示待核问题，不代表实测结果。
2. 用[双向索引]({folder}/{module}_trace.md)从设计行为回查[模型]({folder}/{module}_model.yaml)的来源，再核对[验证计划]({folder}/{module}_verification_plan_zh.md)中的目标、场景、检查和分档。计划项不代表已执行。

## 评审附件

- [交付字段速查](DVSpec/Extensions/delivery.md) · [模型字段](DVSpec/Model/README.md) · [知识库配对](DVSpec/Extensions/verification_bindings.json)。本包的模型格式版本为 `{record['model_version']}`。
- [质量报告]({folder}/{module}_document_quality_review.md)和[逐项复核]({folder}/semantic_review.json)。反馈请给出行为编号、源码行和反例。
- [模块 RTL]({folder}/evidence/{module}.sv)、[端口表]({folder}/evidence/ports.csv)及[证据清单]({folder}/evidence/manifest.json)。源码行号以解压目录为根。{interface_note}{analysis_note}

[文档验收记录]({folder}/validation.json)仅证明文档和证据通过本次检查，不代表硬件功能签核。仿真：{record['simulation']}；形式化：{record['formal']}；语义证明：{record['semantic_proof']}。

解压后在本目录执行 `sha256sum -c SHA256SUMS` 可检查所有成员的完整性。这是静态评审材料，不是可独立构建的工程。
""".encode('utf-8')


def publish_bundle(root: Path, module: str, output_dir: str, accepted: bytes, check_current: Callable[[], None],
                   *, export_figures: bool = False) -> dict:
    """Stage verified bytes, then sign the binding between the ZIP and the acceptance record."""
    output_dir = Path(output_dir).as_posix()
    name = f'{output_dir}/{bundle_name(module)}'
    archive = workspace_file(root, name)
    previous = digest(archive) if archive.exists() else None
    record = json.loads(accepted)
    signed = record['artifact_sha256']

    def accepted_json(relative: str) -> dict:
        data = workspace_file(root, f'{output_dir}/{relative}').read_bytes()
        if hashlib.sha256(data).hexdigest() != signed[relative]:
            raise ValueError(f'{relative} changed before expert review publication; rerun finalize')
        return json.loads(data)

    manifest = accepted_json('evidence/manifest.json')
    allowed = {f'{module}_design_document_zh.md', f'{module}_verification_plan_zh.md', f'{module}_document_quality_review.md',
               f'{module}_model.yaml', f'{module}_trace.md',
               'semantic_review.json', 'evidence/manifest.json', 'evidence/ports.csv',
               f'evidence/{module}.sv', f'evidence/{module}.preprocessed.sv'}
    if manifest['schema_version'] == GENERIC_SCHEMA_VERSION:
        allowed.add('evidence/source_map.json')
    allowed.update(f'evidence/{name}' for name in analysis_evidence_files(manifest))
    design_path = workspace_file(root, f'{output_dir}/{module}_design_document_zh.md')
    allowed.update(path.relative_to(design_path.parent).as_posix() for path in diagram_paths(design_path))
    if signed.keys() - allowed:
        raise ValueError(f'Unexpected expert review evidence: {sorted(signed.keys() - allowed)}; move unrelated files out of evidence and rerun finalize')
    hashes = {f'{output_dir}/{relative}': expected for relative, expected in signed.items()}
    validation_hash = hashlib.sha256(accepted).hexdigest()
    sources = source_files(root, module, output_dir, manifest)
    hashes.update(sources)
    if 'interface_definition' in manifest:
        definition = manifest['interface_definition']
        hashes[definition['path']] = definition['sha256']
    if 'initial_specifications' in manifest:
        initial = manifest['initial_specifications']
        hashes[specifications.INDEX] = initial['index_sha256']
        hashes[specifications.INTENT] = initial['intent_sha256']
        hashes.update(specifications.documents(root, manifest))
    with tempfile.TemporaryDirectory(dir=archive.parent) as temporary:
        staged = Path(temporary) / archive.name
        with ZipFile(staged, 'w', ZIP_DEFLATED) as bundle:
            guide = reading_guide(module, output_dir, record, manifest, accepted_json('semantic_review.json'), set(sources))
            if 'initial_specifications' in manifest:
                guide += '\n[初始资料清单](initial-spec/index.json)与[规格盘点](spec-review/intent.yaml)：按 SRC 对照原文和实现，未提取的资料不作为依据。\n'.encode()
            design_name = f'{module}_design_document_zh.md'
            design = workspace_file(root, f'{output_dir}/{design_name}').read_bytes()
            if hashlib.sha256(design).hexdigest() != signed[design_name]:
                raise ValueError(f'{design_name} changed before figure export; rerun finalize')
            figure_files = atlas(design.decode('utf-8'), include_formal=export_figures,
                                 design_path=f'{output_dir}/{design_name}', root=root, manifest=manifest)
            if export_figures:
                guide += '\n[离线设计图册（SVG、图源与证据编号）](figures/README.md)\n'.encode()
            elif 'figures/README.md' in figure_files:
                guide += '\n[专家参考草图（未核验，非实测；含 SVG 和可编辑图源）](figures/README.md)\n'.encode()
            bundle.writestr('README.md', guide)
            for relative, expected in sorted(hashes.items()):
                path = workspace_file(root, relative)
                fingerprint = hashlib.sha256()
                with path.open('rb') as reader, bundle.open(relative, 'w', force_zip64=True) as writer:
                    while chunk := reader.read(1024 * 1024):
                        fingerprint.update(chunk)
                        writer.write(chunk)
                if fingerprint.hexdigest() != expected:
                    raise ValueError(f'{relative} changed while packaging; restore the accepted source and rerun finalize')
            for member, data in {**figure_files, **offline_reference()}.items():
                if member in hashes:
                    raise ValueError(f'archive path collides with input: {member}')
                bundle.writestr(member, data)
                hashes[member] = hashlib.sha256(data).hexdigest()
            bundle.writestr(f'{output_dir}/validation.json', accepted)
            hashes[f'{output_dir}/validation.json'] = validation_hash
            hashes['README.md'] = hashlib.sha256(guide).hexdigest()
            bundle.writestr('SHA256SUMS', ''.join(f'{value}  {key}\n' for key, value in sorted(hashes.items())))
        with ZipFile(staged) as published:
            invalid = published.testzip()
            if invalid is not None:
                raise ValueError(f'{name}: ZIP integrity check failed for {invalid}; rerun finalize')
        check_current()
        if (digest(archive) if archive.exists() else None) != previous:
            raise ValueError(f'{name} changed during expert review publication; preserve edits and rerun finalize')
        signed_bundle = receipt(root, {'archive': name, 'archive_sha256': digest(staged),
                                       'validation_sha256': validation_hash, 'export_figures': export_figures}, sign=True)
        staged.chmod(0o600)
        os.replace(staged, archive)
    return signed_bundle


def validate_bundle(root: Path, module: str, output_dir: str, *, export_figures: bool = False) -> None:
    """Reject missing, replaced or stale ZIPs without extracting untrusted archives."""
    output_dir = Path(output_dir).as_posix()
    name = f'{output_dir}/{bundle_name(module)}'
    binding = read_json(workspace_file(root, f'{output_dir}/expert_review.json'))
    receipt(root, binding)
    if binding.get('export_figures') is not export_figures:
        raise ValueError(f'{name}: figure export setting differs from this run; rerun finalize')
    if (binding.get('archive') != name or binding.get('archive_sha256') != digest(workspace_file(root, name))
            or binding.get('validation_sha256') != digest(workspace_file(root, f'{output_dir}/validation.json'))):
        raise ValueError(f'{name}: archive does not match current acceptance; rerun finalize')

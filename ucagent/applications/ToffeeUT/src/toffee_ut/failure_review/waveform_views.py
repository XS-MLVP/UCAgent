"""Bundle verified captures and their signed, CASE-local viewer snapshots."""

from hashlib import sha256
from pathlib import Path
import re
from shutil import copyfile
from urllib.parse import quote

from ucagent.util.waveform_viewer import build_waveform_viewer_url, serialize_waveform_metadata

from ..simulation.waveform import viewer_focus, waveform_revision
from ..workspace.paths import cached_digest, file_revision, local_path


WAVE_SUFFIXES = ('.fst', '.vcd', '.usdb', '.fsdb')


def waveform_name(case, suffix, *, replay=False, index=None):
    """Keep the CASE identity on downloaded captures and reserve room for the signed companion."""
    marker = '-reproduce' if replay else f'-{index}' if index is not None else ''
    limit = 255 - len(f'waveform-{marker}{suffix}.json'.encode())
    encoded = case.encode()
    if len(encoded) > limit:
        # A valid directory component can be too long once the prefix and suffixes are added.
        digest = sha256(encoded).hexdigest()[:12]
        case = encoded[:limit - 13].decode('utf-8', errors='ignore') + '-' + digest
    return f'waveform-{case}{marker}{suffix}'


def replay_files(case):
    """Allow only this CASE's replay names, including each viewer companion."""
    names = {waveform_name(case, suffix, replay=True) for suffix in WAVE_SUFFIXES}
    return names | {name + '.json' for name in names}


def view_urls(directory, names):
    """Only admit canonical links to a shipped recording and its own companion in this directory."""
    # Closing a CASE moves the entire directory, but keeps the original report bytes for audit.
    if directory.parent.parts[-3:] == ('docs', 'bugs', 'closed'):
        directory = directory.parent.with_name('open') / directory.name
    return [build_waveform_viewer_url((directory / (name + '.json')).as_posix())
            for name in sorted(names) if name.endswith(WAVE_SUFFIXES) and name + '.json' in names]


def case_view(workspace, destination, name, node, sample):
    """Bind a self-contained view to the delivery path, never to the run or staging directory."""
    meta = (destination / (name + '.json')).relative_to(Path(workspace).resolve()).as_posix()
    payload = dict(schema_version=1, waveform_file=name, test_case=node, signals=[], source_files=[], dut_python_path=None)
    if sample:
        payload.update(viewer_focus(sample))
    return build_waveform_viewer_url(meta), serialize_waveform_metadata(workspace, meta, payload)


def stage_waveform(root, record, relative, *, workspace, destination, staged, name, node, sample, local_link=True):
    """Copy one immutable revision without buffering it, and stage the matching view and reader link."""
    source, revision = waveform_revision(root, record, relative)
    with source.open('rb') as stream:
        header = stream.read(256)
    suffix = source.suffix.lower()
    if (not header or suffix not in WAVE_SUFFIXES or suffix != Path(name).suffix
            or suffix == '.fst' and header[:1] not in (b'\x00', b'\xfe')
            or suffix == '.vcd' and not header.lstrip().startswith(b'$')):
        raise ValueError(f'Unrecognized recorded waveform: {relative}')
    copyfile(source, staged / name)
    if local_path(root, relative).resolve(strict=True) != source or file_revision(source) != revision:
        raise ValueError(f'Waveform changed while copying: {relative}')
    if destination is None:
        # Flat historical handoffs are compared byte-for-byte to the original delivery.
        link = f'[打开 {name}]({name})' + (f"，看时间戳 **{sample['at_time']}**" if sample else '')
        return {name: cached_digest(staged / name)}, link
    url, metadata = case_view(workspace, destination, name, node, sample)
    companion = name + '.json'
    (staged / companion).write_bytes(metadata)
    # Publish the view first: as soon as the recording is visible, Web can reuse the signed file.
    files = {item: cached_digest(staged / item) for item in (companion, name)}
    if sample:
        at = sample['at_time']
        window = f"，窗口 `[{sample['begin_time']}, {sample['end_time']})`" if 'begin_time' in sample else ''
        signals = ', '.join(viewer_focus(sample)['signals'])
        fence = '`' * (1 + max((len(run) for run in re.findall(r'`+', signals)), default=0))
        link = f'[打开波形并定位]({url}){window}，时间戳 **{at}**，信号 {fence} {signals} {fence}'
    else:
        link = f'[查看波形]({url})（原轮已采集，未核对采样）'
    return files, f'{link} · [波形原文件]({quote(name, safe="")})' if local_link else link

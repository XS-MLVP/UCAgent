"""Render, validate and export one RTL2Spec document package for any consumer."""

import hashlib
from dataclasses import dataclass
from pathlib import Path

from ._standard import Package, RevisionRecord, model_files, validate_package
from .documents import diagram_paths
from .evidence import read_json


class ModelViewError(ValueError):
    """Identify a projection that cannot be verified or safely replaced."""

    def __init__(self, filename, message):
        """Keep the affected filename available for the stage diagnostic."""
        self.filename = filename
        super().__init__(f"{filename}{message}")


@dataclass(frozen=True)
class Delivery:
    """Keep the validated file bytes and configuration together until export."""

    files: dict[Path, bytes]
    package: Package

    @property
    def config(self) -> str:
        """Return the configuration checked against the actual delivery bytes."""
        return self.package.model.config

    def asset_hashes(self) -> dict[str, str]:
        """Pin the linked figures actually copied, not paths supplied in a review record."""
        return {path.as_posix(): hashlib.sha256(data).hexdigest()
                for path, data in self.files.items() if path.parent != Path('.')}

    def copy_to(self, destination: Path) -> None:
        """Preflight all destination conflicts before copying any document bytes."""
        if destination.is_symlink() or destination.exists() and not destination.is_dir():
            raise ValueError(f"Document directory conflict: {destination}")
        for name, data in self.files.items():
            target = destination / name
            if target.parent.is_symlink() or (target.parent.exists() and not target.parent.is_dir()):
                raise ValueError(f"Document directory conflict: {target.parent}")
            if target.is_symlink() or target.exists() and (not target.is_file() or target.read_bytes() != data):
                raise ValueError(f"Document target conflict: {target}")
        for name, data in self.files.items():
            target = destination / name
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as stream:
                    stream.write(data)


def delivery_files(source: Path, module: str, config: str | None = None, *, include_specs: bool = True) -> Delivery:
    """Bind all exported views to one snapshot, including an offline reuse directory."""
    paths = [source / name for name in model_files(module)]
    for path in paths:
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Document source is not a file: {path}")
    payload = {path: path.read_bytes() for path in paths}
    design = paths[1]
    package = validate_package({path.name: data for path, data in payload.items()}, module, config)
    model = package.model
    for image in diagram_paths(design, text=package.design):
        if not image.is_file() or image.resolve() != source.resolve() / image.relative_to(source):
            raise ValueError(f'Document source is not a file: {image}')
        payload[image] = image.read_bytes()
    receipt = source / 'validation.json'
    if receipt.exists() or receipt.is_symlink():
        if receipt.is_symlink() or not receipt.is_file():
            raise ValueError(f'Invalid acceptance file: {receipt}')
        accepted = read_json(receipt)
        if (accepted.get('module') != module or accepted.get('config') != model.config
                or not isinstance(accepted.get('checks'), dict) or accepted['checks'].get('ok') is not True
                or not isinstance(accepted.get('artifact_sha256'), dict)
                or any(accepted['artifact_sha256'].get(path.relative_to(source).as_posix()) != hashlib.sha256(data).hexdigest()
                       for path, data in payload.items())):
            raise ValueError(f'{receipt}: 交付文件与验收记录不一致，请重新复核')
    from .review import behavior_ids

    identifiers = behavior_ids(package.design)
    if sorted(identifiers) != sorted(model.behaviors):
        raise ValueError(f'{design}: 设计行为与模型不一致，请重新复核')
    specs = sorted((source / 'specs').rglob('*_spec.md')) if include_specs else []
    files = {path.relative_to(source): data for path, data in payload.items()}
    for path in specs:
        if not path.is_file() or path.is_symlink() or path.resolve() != source.resolve() / path.relative_to(source):
            raise ValueError(f"Document source is not a file: {path}")
        name = Path(path.name)
        if name in files:
            raise ValueError(f"Flattened document name collision: {path}")
        files[name] = path.read_bytes()
    delivery = Delivery(files, package)
    revision = source / 'revision.yaml'
    if revision.exists() or revision.is_symlink():
        if revision.is_symlink() or not revision.is_file():
            raise ValueError(f'Invalid revision file: {revision}')
        data = revision.read_bytes()
        record = RevisionRecord.parse_for(data.decode(), package)
        if record.assets != delivery.asset_hashes():
            raise ValueError(f'{revision}: linked assets differ from the published revision')
        files[Path(revision.name)] = data
    return delivery

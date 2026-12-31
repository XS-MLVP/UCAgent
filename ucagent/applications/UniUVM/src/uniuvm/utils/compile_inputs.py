"""Track the source inputs referenced by a simulator invocation."""

from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import re
import shlex
from shutil import which


_INCLUDE = re.compile(r'(?:\x60include|^\s*#\s*include)\s+"([^"\n]+)"', re.MULTILINE)
_FILELIST_COMMENT = re.compile(r"//[^\n]*|/\*[\s\S]*?\*/")
_SOURCE_SUFFIXES = {".sv", ".svh", ".v", ".vh", ".vhd", ".vhdl", ".c", ".cc", ".cpp", ".h", ".hh", ".hpp"}
_OUTPUT_OPTIONS = {"-o", "-l", "-Mdir", "-cm_dir", "-cm_name", "-CFLAGS", "-LDFLAGS"}


def _path(value: str, directory: Path) -> Path:
    return (directory / os.path.expandvars(value)).resolve()


def _compile_input_files(argv: list[str], cwd: Path) -> set[Path]:
    files: set[Path] = set()
    include_dirs = [cwd]
    filelists: set[tuple[Path, Path]] = set()
    library_dirs = set()
    pending = [(iter(argv[1:]), cwd)]

    while pending:
        args, base = pending.pop()
        for argument in args:
            if argument in {"-f", "-F", "-v", "-y"}:
                name = next(args, None)
                if name is None:
                    raise ValueError(f"Missing path after {argument} in compile command")
                path = _path(name, base)
                if argument == "-y":
                    library_dirs.add(path)
                    continue
                if argument == "-v":
                    files.add(path)
                    continue
                filelist = path
                nested_base = filelist.parent if argument == "-F" else cwd
                visit = filelist, nested_base
                if visit not in filelists:
                    filelists.add(visit)
                    files.add(filelist)
                    text = filelist.read_text(encoding="utf-8")
                    nested = iter(shlex.split(_FILELIST_COMMENT.sub("", text), comments=True))
                    pending.extend(((args, base), (nested, nested_base)))
                    break
            elif argument.startswith("+incdir+"):
                include_dirs.extend(_path(name, base) for name in argument[len("+incdir+"):].split("+") if name)
            elif argument in _OUTPUT_OPTIONS:
                next(args, None)
            elif not argument.startswith(("-", "+")):
                candidate = _path(argument, base)
                if candidate.is_file():
                    files.add(candidate)

    for directory in library_dirs:
        files.update(path.resolve() for path in directory.rglob("*") if path.is_file() and path.suffix in _SOURCE_SUFFIXES)
    remaining = [path for path in files if path.suffix in _SOURCE_SUFFIXES]
    examined: set[Path] = set()
    while remaining:
        source = remaining.pop()
        if source in examined:
            continue
        examined.add(source)
        for name in _INCLUDE.findall(source.read_text(encoding="utf-8", errors="replace")):
            for directory in (source.parent, *include_dirs):
                header = _path(name, directory)
                if header.is_file() and header not in examined:
                    files.add(header)
                    remaining.append(header)
    return files


def fingerprint_compile_inputs(argv: list[str], build: Path, config: dict) -> str:
    """Hash the build command and the files it supplies to the compiler."""
    build = build.resolve()
    contents = {}
    for path in _compile_input_files(argv, build):
        name = "{build}/" + path.relative_to(build).as_posix() if path.is_relative_to(build) else str(path)
        if path == build / "tb/filelist.f":
            # Match the command normalization below for absolute paths inside the file list.
            normalized = path.read_bytes().replace(bytes(build), b"{build}")
            contents[name] = sha256(normalized).hexdigest()
            continue
        with path.open("rb") as stream:
            contents[name] = file_digest(stream, "sha256").hexdigest()
    command = [argument.replace(str(build), "{build}") for argument in argv]
    inputs = [config, which(argv[0]), command, contents]
    return sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()

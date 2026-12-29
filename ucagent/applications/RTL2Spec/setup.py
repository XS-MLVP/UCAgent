"""Bundle repository notices and the standalone DVSpec reference in source releases."""

from pathlib import Path
from shutil import copy2, copytree

from setuptools import setup
from setuptools.command.sdist import sdist


project = Path(__file__).resolve().parent
repository = project.parents[2]


class SourceRelease(sdist):
    def make_release_tree(self, base_dir, files):
        super().make_release_tree(base_dir, files)
        release = Path(base_dir)
        standard = Path('standards/DVSpec')
        source = project / standard if (project / 'PKG-INFO').is_file() else project.parent / 'DVSpec'
        target = release / standard
        copytree(source / 'src/dvspec/spec', target / 'src/dvspec/spec')
        (target / 'docs').mkdir()
        for document in ('README.md', 'docs/integration.md', 'docs/api.md'):
            copy2(source / document, target / document)
        for document in (release / 'README.md', *(release / 'docs').glob('*.md')):
            content = document.read_text(encoding='utf-8')
            if '../DVSpec/' in content:
                document.unlink()
                document.write_text(content.replace('../DVSpec/', 'standards/DVSpec/'), encoding='utf-8')


generated = []
try:
    if not (project / "PKG-INFO").is_file() and (repository / "ucagent/__init__.py").is_file():
        # Setuptools reads license files before running individual build commands.
        # Exclusive creation protects any unexpected plugin-local policy files.
        for name in ("LICENSE", "NOTICE.md"):
            content = (repository / name).read_bytes()
            target = project / name
            with target.open("xb") as stream:
                generated.append(target)
                stream.write(content)
    else:
        # A published sdist already contains these copies and needs no checkout.
        for name in ("LICENSE", "NOTICE.md"):
            if not (project / name).is_file():
                raise FileNotFoundError(
                    f"Missing {name}: build from the UCAgent checkout or a complete plugin sdist."
                )
    setup(cmdclass={'sdist': SourceRelease})
finally:
    for target in generated:
        target.unlink()

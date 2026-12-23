"""Install a ToffeeUT development environment."""

import argparse
from pathlib import Path
import subprocess
import venv


def main():
    """Install from the selected source checkout and verify the active runtime."""
    plugin = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ucagent", type=Path, default=plugin.parents[2])
    parser.add_argument("--venv", type=Path, default=plugin / ".venv")
    args = parser.parse_args()
    source, environment = args.ucagent.resolve(), args.venv.absolute()
    if not (source / "ucagent/core/plugins.py").is_file():
        parser.error("--ucagent must name a decoupling UCAgent source checkout")
    if not (environment / "pyvenv.cfg").exists():
        if environment.exists() and any(environment.iterdir()):
            parser.error("--venv must name a new directory or an existing clean virtual environment")
        venv.EnvBuilder(with_pip=True).create(environment)
    python = environment / "bin/python"
    check = subprocess.run([str(python), "-c", "from importlib.metadata import packages_distributions; "
                            "from sys import exit; "
                            "exit(bool(set(packages_distributions().get('toffee', ())) - {'uc-toffee'}))"])
    if check.returncode:
        parser.error("Cannot verify exclusive ownership of the toffee package. Select a clean --venv.")
    subprocess.run([str(python), "-m", "pip", "install",
                    "-r", str(source / "requirements.txt"),
                    "-r", str(plugin / "requirements.txt"), "build"], check=True)
    subprocess.run([str(python), "-m", "pip", "install", "--no-deps", "-e", str(plugin)], check=True)
    location = subprocess.check_output(
        [str(python), "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"], text=True
    ).strip()
    (Path(location) / "ucagent-source.pth").write_text(str(source) + "\n")
    subprocess.run([str(python), "-c", "from toffee_ut.simulation.pytest_runner import runtime_info; print(runtime_info())"], check=True)
    print(f"Ready: {python} -m ucagent --validate-plugin {plugin}")


if __name__ == "__main__":
    main()

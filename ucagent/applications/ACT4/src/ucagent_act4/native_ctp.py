"""Generate and render CTP tables for only the selected native suite."""

from pathlib import Path
import re
import shutil

from .xiangshan_bundle import safe_path, sha256


def uses_ctpgen(checkout: Path) -> bool:
    """Select the native CTP and UDB consumers shipped by the imported ACT revision."""
    return safe_path(checkout, 'generators/ctp/src/ctpgen/cli.py').is_file()


def validate_ctp_scope(checkout, suite, kind, assets, chapters, published, directory, run, results):
    """Validate selected plan and rule tables, then render only their declared CTP chapter includes."""
    scope = checkout.parent / "ctp-scope"
    scope.mkdir()
    (scope / "coverpoints/norm").mkdir(parents=True)
    (scope / "coverpoints/param").mkdir(parents=True)
    modern = uses_ctpgen(checkout)

    def stage(relative):
        target = safe_path(scope, relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(safe_path(checkout, relative), target)

    for plan in assets["native_plans"]:
        stage(plan)
    members = {suite, *assets["native_suites"], *(Path(plan).stem for plan in assets["native_plans"])}
    mappings, parameters = [], []
    for name in sorted(members):
        mapping = f"coverpoints/norm/{name}.yaml"
        if name == suite or safe_path(checkout, mapping).exists():
            stage(mapping)
            mappings.append(name)
        parameter = f"coverpoints/param/{name}.yaml"
        if safe_path(checkout, parameter).exists() or (name == suite and assets["parameters"]["status"] == "required"):
            stage(parameter)
            parameters.append(name)
        coverage = f"coverpoints/priv/{name}_coverage.svh"
        if kind == "privileged" and safe_path(checkout, coverage).exists():
            stage(coverage)
            if modern:
                text = safe_path(scope, coverage).read_text(encoding='utf-8')
                for include in set(re.findall(r'(?m)^\s*`include\s+"([^"]+)"', text)):
                    if include.endswith('.svh'):
                        stage(f'coverpoints/{include}' if '/' in include else f'coverpoints/priv/{include}')

    generated = checkout / "docs/ctp/build/generated"
    generator = checkout / "generators/ctp"
    python_runner = ["mise", "exec", "--", "uv", "run"]

    def generate(name, argv, tables, **selection):
        for table in tables:
            if safe_path(generated, table).exists():
                raise ValueError(f"Selected CTP table already exists before generation: {table}")
        result = run(name, [*python_runner, *argv], checkout)
        result.update(selection)
        results.append(result)
        if result["status"] == "passed":
            for table in tables:
                path = safe_path(generated, table)
                if not path.is_file() or not path.stat().st_size:
                    result.update(status="failed", reason=f"Missing generated CTP table: {table}")
                    break
        return result["status"] == "passed"

    plans = [Path(name).with_suffix(".adoc").as_posix() for name in assets["native_plans"]]
    norm_tables = [f"norm/{name}_norm_rules.adoc" for name in mappings]
    param_tables = [f"param/{name}_parameters.adoc" for name in parameters]
    norm_dir, param_dir = scope / "coverpoints/norm", scope / "coverpoints/param"
    if modern:
        argv = ['ctpgen', 'docs', '--root', str(scope), '--norm-rules', str(published), '--output', str(generated)]
        if not generate('ctp_suite_tables', argv, plans + norm_tables + param_tables, plans=assets['native_plans'],
                        norm_mappings=mappings, parameter_mappings=parameters):
            return
    else:
        if kind == "privileged":
            argv = [str(generator / "generate_priv_testplans.py"),
                    "--plans", str(scope / "testplans/priv"), "--norm", str(scope / "coverpoints/norm"),
                    "--json", str(published), "--coverage", str(scope / "coverpoints/priv"),
                    "--out", str(generated / "testplans/priv")]
        else:
            plan_files = [str(safe_path(scope, name)) for name in assets["native_plans"]]
            argv = [str(generator / "transpose_csv.py"),
                    "--out", str(generated / "testplans"), *plan_files]
        if not generate("ctp_testplans", argv, plans, plans=assets["native_plans"]):
            return
        if not generate("ctp_suite_tables", [str(generator / "generate_norm_table.py"), "--json", str(published),
                                            "--yaml", str(norm_dir), "--param", str(param_dir), "--out", str(generated / "norm")],
                        norm_tables, norm_mappings=mappings):
            return
        if parameters and not generate("ctp_suite_parameters", [str(generator / "generate_param_table.py"),
                                        "--yaml", str(param_dir), "--out", str(generated / "param")],
                                        param_tables, parameter_mappings=parameters):
            return

    norm = f"norm/{suite}_norm_rules.adoc"
    param = f"param/{suite}_parameters.adoc"

    includes = [*(plan.replace("testplans/", "{testplansdir}/", 1) for plan in plans), norm]
    if param in param_tables and f"include::../{param}[]" not in (generated / norm).read_text().splitlines():
        includes.append(param)
    chapter_lines = {line for chapter in chapters for line in safe_path(checkout, chapter).read_text().splitlines()}
    directives = [f"include::{target}[]" for target in includes]
    missing = set(directives) - chapter_lines
    if missing:
        raise ValueError(f"Missing selected CTP includes in {chapters}: {sorted(missing)}")
    directives.extend(f"include::{table}[]" for table in norm_tables + param_tables if table not in {norm, param}
                      and f"include::{table}[]" in chapter_lines)

    document = safe_path(checkout, "docs/ctp/src/act4-suite-tables.adoc")
    outputs = [safe_path(checkout, f"docs/ctp/build/{document.stem}.{extension}") for extension in ("html", "pdf")]
    if any(output.exists() for output in outputs):
        raise ValueError("Selected CTP render requires fresh outputs in the isolated checkout")
    with document.open("x", encoding="utf-8") as stream:
        stream.write(f"= {suite} CTP tables\n:testplansdir: testplans\ninclude::../common/adoc_common.adoc[]\n\n"
                     + "\n\n".join(directives) + "\n")
    inputs = ['--old-file=build/generated/.stamp'] if modern else ['--old-file=testplans', '--old-file=normrules', f'REPO_ROOT={scope}']
    render_result = run("ctp_suite_render", ["make", "-C", "docs/ctp", *inputs, f"DOCS={document.stem}", "build"], checkout)
    results.append(render_result)
    if render_result["status"] != "passed":
        return
    for output, signature in zip(outputs, (b"<!DOCTYPE html>", b"%PDF-"), strict=True):
        if not output.is_file() or not output.stat().st_size:
            render_result.update(status="failed", reason=f"No selected-suite CTP render produced: {output.name}")
            return
        with output.open("rb") as stream:
            if stream.read(len(signature)) != signature:
                render_result.update(status="failed", reason=f"Invalid selected-suite CTP render: {output.name}")
                return
        retained = safe_path(directory, output.name)
        shutil.copyfile(output, retained)
        render_result.setdefault("outputs", {})[retained.name] = sha256(retained)

"""Check independent sync and removal of the optional testbench sections."""

import yaml

from generator_test_support import GeneratorCLITestCase
from ucuvmgen.testbench import check_testbench, refresh_testbench_preview


class OptionalSectionsTest(GeneratorCLITestCase):
    def test_wired_preview_precedes_coverage_and_test_registration(self) -> None:
        bench = self.init_testbench()
        self.configure_rtl(bench)
        plan = self.write_testplan()
        description = bench.read_bytes()

        written = refresh_testbench_preview(bench, testplan=plan)
        self.assertIn(self.project / "preview/tb_top.sv", written)
        check_testbench(bench, testplan=plan).wired_preview.raise_for_errors()
        preview = self.project / "preview"
        self.assert_generated_contains(preview / "tb_top.sv", ".data_o(dut_data_o)")
        self.assertFalse((preview / "env/design_coverage.svh").exists())
        self.assertFalse((preview / "tests/smoke.svh").exists())
        self.assertEqual(bench.read_bytes(), description)

        self.cli("testbench", "coverage", "-s", bench, "--testplan", plan)
        check_testbench(bench, testplan=plan).wired_preview.raise_for_errors()
        self.assertTrue((preview / "env/design_coverage.svh").is_file())
        self.assertEqual(self.description(bench)["tests"], {})
        self.cli("testbench", "generate", bench, error="tests.cases does not match testplan.yaml")

        self.cli("testbench", "tests", "-s", bench, "--testplan", plan)
        check_testbench(bench, testplan=plan).wired_preview.raise_for_errors()
        self.assertTrue((preview / "tests/smoke.svh").is_file())

    def test_preview_cli_requires_an_explicit_plan_and_refreshes_wiring(self) -> None:
        bench = self.init_testbench()
        self.configure_rtl(bench)
        plan = self.write_testplan()
        self.cli("testbench", "generate", bench, error="Coverage group paths do not match")
        before = self.sources(self.project)
        self.cli("testbench", "preview", bench, error="required: --testplan")
        self.assert_restored(before, self.project)

        self.cli("testbench", "preview", bench, "--testplan", plan)
        self.assert_generated_contains(self.project / "preview/tb_top.sv", ".data_o(dut_data_o)")
        self.assertEqual(bench.read_bytes(), before[bench.relative_to(self.project)])
        self.assertEqual(plan.read_bytes(), before[plan.relative_to(self.project)])
        self.assertFalse((self.project / "generated").exists())

    def test_preview_checks_obsolete_paths_before_writing(self) -> None:
        bench = self.init_testbench()
        self.configure_rtl(bench)
        plan = self.write_testplan()
        obsolete = self.project / "preview/env/design_env.svh"
        spec = self.description(bench)
        spec["name"] = "replacement"
        self.write_description(bench, spec)
        before = self.sources(self.project)

        def protect(path):
            if path == obsolete:
                raise ValueError("Cannot remove this preview")

        with self.assertRaisesRegex(ValueError, "Cannot remove this preview"):
            refresh_testbench_preview(bench, testplan=plan, check_path=protect)
        self.assert_restored(before, self.project)

        refresh_testbench_preview(bench, testplan=plan)
        self.assertFalse(obsolete.exists())
        self.assertTrue((self.project / "preview/env/replacement_env.svh").is_file())

    def test_scoreboard_can_include_a_reference_model(self) -> None:
        bench = self.init_testbench()
        self.configure_rtl(bench)
        checks = self.project / "fills/scoreboard_checks.svh"
        checks.write_text("int checked_count;\n", encoding="utf-8")
        self.cli("testbench", "generate", bench)
        generated = self.project / "generated"
        baseline = self.sources(generated)
        original = bench.read_bytes()

        spec = self.description(bench)
        spec["env"]["scoreboards"]["scoreboard"]["reference_model"] = "fills/reference_model.svh"
        self.write_description(bench, spec)
        self.cli("testbench", "generate", bench, error="scoreboard.reference_model references a missing file")
        self.assert_restored(baseline, generated)

        model = self.project / "fills/reference_model.svh"
        model.write_text("class ref_model; endclass\n", encoding="utf-8")
        self.cli("testbench", "generate", bench)
        source = (generated / "env/design_scoreboard.svh").read_text(encoding="utf-8")
        self.assertLess(source.index('`include "fills/reference_model.svh"'), source.index("int checked_count;"))
        report = check_testbench(bench)
        report.scoreboards.raise_for_errors()
        report.wired_syntax.raise_for_errors()

        bench.write_bytes(original)
        self.cli("testbench", "generate", bench)
        self.assert_restored(baseline, generated)

    def test_remove_coverage_keeps_tests_and_allows_regeneration(self) -> None:
        bench = self.init_testbench()
        self.configure_rtl(bench)
        plan = self.write_testplan()
        original_plan = plan.read_bytes()
        self.cli("testbench", "coverage", "-s", bench, "--testplan", plan)
        self.cli("testbench", "tests", "--sync", bench, "--testplan", plan)
        spec = self.description(bench)
        fill = self.project / spec["env"]["coverage"]["groups"]["transfer"]
        coverage_source = b"cp_kind: coverpoint observed.source;\n"
        fill.write_bytes(coverage_source)
        case_fill = self.project / spec["tests"]["cases"]["smoke"]
        case_fill.write_text('$display("Smoke");\n', encoding="utf-8")

        generated = self.project / "generated"
        self.cli("testbench", "generate", bench)
        before = self.sources(generated)
        component = generated / "env/design_coverage.svh"
        self.assertTrue(component.is_file())
        self.cli("testbench", "coverage", "--delete", bench)
        self.assertNotIn("coverage", self.description(bench)["env"])
        self.assertEqual(self.description(bench)["tests"], spec["tests"])
        self.assertFalse((self.project / "preview/env/design_coverage.svh").exists())
        self.assert_restored(before, generated)
        self.assertEqual(fill.read_bytes(), coverage_source)
        self.assertEqual(plan.read_bytes(), original_plan)

        self.cli("testbench", "generate", bench)
        self.assertTrue((generated / "tests/smoke.svh").is_file())
        self.assertFalse(component.exists())
        self.assertNotIn("coverage", (generated / "env/design_env.svh").read_text(encoding="utf-8"))

        self.cli("testbench", "coverage", "--sync", bench, "--testplan", plan)
        self.cli("testbench", "generate", bench)
        self.assert_restored(before, generated)

    def test_remove_tests_keeps_coverage_and_allows_regeneration(self) -> None:
        bench = self.init_testbench()
        self.configure_rtl(bench)
        plan = self.write_testplan()
        original_plan = plan.read_bytes()
        self.cli("testbench", "coverage", "--sync", bench, "--testplan", plan)
        self.cli("testbench", "tests", "-s", bench, "--testplan", plan)
        spec = self.description(bench)
        fill = self.project / spec["tests"]["cases"]["smoke"]
        body = b'$display("Smoke");\n'
        fill.write_bytes(body)
        shared = self.project / spec["tests"]["hierarchical_sequences"]
        shared.write_bytes(b"// Shared sequences\n")

        generated = self.project / "generated"
        self.cli("testbench", "generate", bench)
        before = self.sources(generated)
        self.cli("testbench", "tests", "-d", bench)
        self.assertNotIn("tests", self.description(bench))
        self.assertEqual(self.description(bench)["env"]["coverage"], spec["env"]["coverage"])
        preview = self.project / "preview"
        self.assertEqual(self.sources(preview / "tests"), {})
        self.assertNotIn("design_test_pkg", (preview / "tb_top.sv").read_text(encoding="utf-8"))
        self.assert_restored(before, generated)
        self.assertEqual(fill.read_bytes(), body)
        self.assertEqual(shared.read_bytes(), b"// Shared sequences\n")
        self.assertEqual(plan.read_bytes(), original_plan)

        self.cli("testbench", "generate", bench)
        self.assertTrue((generated / "env/design_coverage.svh").is_file())
        self.assertEqual(self.sources(generated / "tests"), {})
        self.assertNotIn("design_test_pkg", (generated / "tb_top.sv").read_text(encoding="utf-8"))
        self.cli("testbench", "tests", "--sync", bench, "--testplan", plan)
        self.cli("testbench", "generate", bench)
        self.assert_restored(before, generated)

    def test_remove_without_testplan_preserves_flow_style_siblings_and_is_repeatable(self) -> None:
        bench = self.init_testbench()
        self.configure_rtl(bench)
        original = self.description(bench)
        original["env"] = {"coverage": {}, **original["env"]}
        bench.write_text(
            "# project header\n" + yaml.safe_dump(original, default_flow_style=True, sort_keys=False) + "# project end\n",
            encoding="utf-8",
        )

        self.cli("testbench", "coverage", "-d", bench)
        self.cli("testbench", "tests", "-d", bench)
        remaining = bench.read_text(encoding="utf-8")
        self.assertTrue(remaining.startswith("# project header\n"))
        self.assertTrue(remaining.endswith("# project end\n"))
        del original["tests"]
        del original["env"]["coverage"]
        self.assertEqual(self.description(bench), original)

        self.cli("testbench", "coverage", "--delete", bench)
        self.cli("testbench", "tests", "--delete", bench)
        self.assertEqual(bench.read_text(encoding="utf-8"), remaining)
        self.cli("testbench", "generate", bench)
        self.assert_generated_contains(self.project / "generated/tb_top.sv", ".data_o(dut_data_o)")

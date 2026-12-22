"""Check that CLI synchronization uses only the supplied test plan path."""

from pathlib import Path

from generator_test_support import GeneratorCLITestCase


class ExplicitTestplanTest(GeneratorCLITestCase):
    def test_sync_requires_a_testplan_even_if_one_exists_beside_the_bench(self) -> None:
        bench = self.init_testbench()
        self.write_testplan()
        before = self.sources(self.project)
        for section in ("coverage", "tests"):
            with self.subTest(section=section):
                self.cli("testbench", section, "-s", bench, error="requires --testplan")
                self.assert_restored(before, self.project)

    def test_selecting_a_different_plan_does_not_record_its_path_in_the_bench(self) -> None:
        bench = self.init_testbench()
        self.configure_rtl(bench)
        default_plan = self.write_testplan()
        custom_dir = self.project / "plans"
        custom_dir.mkdir()
        custom_plan = custom_dir / "external.yaml"
        custom = self.description(default_plan)
        custom["covergroups"][0]["id"] = "external_cg"
        custom["covergroups"][0]["desc"] = "Coverage from the selected outside plan."
        case = custom["testpoints"][0]["cases"][0]
        case["id"] = "external_test"
        case["stimulus"] = "Stimulus from the selected outside plan."
        self.write_description(custom_plan, custom)

        self.cli("testbench", "coverage", "-s", bench, "--testplan", Path("plans/external.yaml"))
        self.cli("testbench", "tests", "--sync", bench, "--testplan", custom_plan)
        spec = self.description(bench)
        self.assertEqual(set(spec), {"name", "tb", "env", "tests"})
        self.assertNotIn("external.yaml", bench.read_text(encoding="utf-8"))
        self.assertEqual(set(spec["env"]["coverage"]["groups"]), {"external_cg"})
        self.assertEqual(set(spec["tests"]["cases"]), {"external_test"})
        generated = self.project / "generated"
        coverage = generated / "env/design_coverage.svh"
        case_source = generated / "tests/external_test.svh"
        preview = self.project / "preview"
        self.assert_generated_contains(preview / "env/design_coverage.svh", "Coverage from the selected outside plan.")
        self.assert_generated_contains(preview / "tests/external_test.svh", "Stimulus from the selected outside plan.")
        self.assertFalse(generated.exists())

        for filename in spec["tests"]["cases"].values():
            (self.project / filename).write_text('$display("external case");\n', encoding="utf-8")
        self.cli("testbench", "generate", bench, "--testplan", custom_plan)
        self.assert_generated_contains(case_source, '$display("external case");')
        self.assert_generated_contains(coverage, "Coverage from the selected outside plan.")

        default_plan.unlink()
        self.cli("testbench", "generate", bench)
        self.assert_generated_contains(coverage, "covergroup cg_external_cg")
        self.assert_generated_contains(case_source, "class external_test_test")
        before = self.sources(generated)
        self.cli("testbench", "tests", "-d", bench)
        self.assert_generated_contains(preview / "env/design_coverage.svh", "covergroup cg_external_cg")
        self.assertFalse((preview / "tests/external_test.svh").exists())
        self.assert_restored(before, generated)

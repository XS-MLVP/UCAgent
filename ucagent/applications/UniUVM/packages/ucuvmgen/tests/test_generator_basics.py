"""Check Agent and Testbench initialization, configuration, and full generation."""

from dataclasses import asdict
import json
from pathlib import Path
import subprocess
import sys

from generator_test_support import GeneratorCLITestCase
from ucuvmgen.testbench import check_testbench


class GeneratorBasicsTest(GeneratorCLITestCase):
    def test_agent_init_sets_up_empty_fills_without_sequences(self) -> None:
        self.cli("agent", "init", "bus")
        agent = self.project / "bus_agent"
        description = self.description(agent / "agent.yaml")
        self.assertEqual(description["name"], "bus")
        self.assertEqual(description["sequences"], {})
        self.assertEqual(description["interface"]["drives"], [])
        self.assertNotIn("response_transaction", description)
        paths = (
            description["interface"]["declarations"],
            description["transaction"]["definition"],
            description["agent"]["driver"]["drive_trans"],
            description["agent"]["monitor"]["collect_trans"],
        )
        self.assertEqual(self.sources(agent / "fills"), {
            Path(path).relative_to("fills"): b"" for path in paths
        })
        self.assert_generated_contains(agent / "preview/bus_agent_pkg.sv", "bus_agent.svh")
        self.assertFalse((agent / "preview/sequence").exists())
        self.assertFalse((agent / "generated").exists())

    def test_agent_init_builds_only_requested_sequences_and_response(self) -> None:
        self.cli("agent", "init", "bus", "--response", "--sequence", "read", "--sequence", "write")
        agent = self.project / "bus_agent"
        description = self.description(agent / "agent.yaml")
        self.assertEqual(description["sequences"], {
            "read": "fills/sequences/bus_read_seq.svh",
            "write": "fills/sequences/bus_write_seq.svh",
        })
        response = agent / description["response_transaction"]["definition"]
        self.assertEqual(response.read_bytes(), b"")
        self.assert_generated_contains(agent / "preview/bus_rsp_pkg.sv", "class bus_rsp")
        package = agent / "preview/sequence/bus_seq_pkg.sv"
        for operation, filename in description["sequences"].items():
            with self.subTest(operation=operation):
                fill = agent / filename
                self.assertEqual(fill.read_bytes(), b"")
                self.assert_generated_contains(package, f"class bus_{operation}_seq")
                fill.write_text("virtual task body();\nendtask\n", encoding="utf-8")
        self.assert_generated_contains(package, "bus_txn_pkg::bus_txn, bus_rsp_pkg::bus_rsp")

        interface = agent / description["interface"]["declarations"]
        interface.write_text("logic request_ready;\n", encoding="utf-8")
        complete = agent / "complete"
        self.cli("agent", "generate", agent / "agent.yaml", "-o", complete)
        self.assert_generated_contains(complete / "bus_if.sv", "logic request_ready;")
        self.assert_generated_contains(complete / "sequence/bus_seq_pkg.sv", "virtual task body();")
        self.assertTrue((complete / "bus_agent_pkg.sv").is_file())

    def test_agent_check_validates_implementation_and_syntax_without_writing(self) -> None:
        self.cli("agent", "init", "bus", "--response", "--sequence", "read")
        agent = self.project / "bus_agent"
        spec = agent / "agent.yaml"
        document = self.description(spec)
        document["interface"]["drives"] = ["data"]
        self.write_description(spec, document)
        driver = agent / document["agent"]["driver"]["drive_trans"]
        sequence = agent / document["sequences"]["read"]
        implementations = {
            agent / document["interface"]["declarations"]: "logic data;\n",
            agent / document["transaction"]["definition"]: "bit data;\n",
            agent / document["response_transaction"]["definition"]: "bit done;\n",
            driver: "vif.data = item.data;\n",
            agent / document["agent"]["monitor"]["collect_trans"]: "@(vif.data);\n",
            sequence: "virtual task body(); endtask\n",
        }

        command = [sys.executable, "-m", "ucuvmgen", "agent", "check", str(spec)]

        def run_check(code: int) -> dict:
            before = self.sources(agent)
            result = subprocess.run(command, cwd=self.project, capture_output=True, text=True)
            self.assertEqual(result.returncode, code, result.stdout + result.stderr)
            self.assert_restored(before, agent)
            return json.loads(result.stdout)

        issue, = run_check(1)["issues"]
        self.assertEqual(issue["check"], "agent")
        self.assertIn("transaction.definition still needs an implementation", issue["message"])

        for path, implementation in implementations.items():
            path.write_text(implementation, encoding="utf-8")
        self.assertEqual(run_check(0), {"issues": [], "pending": []})
        preview = agent / "preview/bus_if.sv"
        original = preview.read_bytes()
        preview.unlink()
        issue, = run_check(1)["issues"]
        self.assertEqual(issue["check"], "preview")
        self.assertIn(str(preview), issue["message"])
        preview.write_bytes(original)

        driver.write_text("// Implementation pending\n", encoding="utf-8")
        issue, = run_check(1)["issues"]
        self.assertIn("agent.driver.drive_trans still needs an implementation", issue["message"])
        driver.write_text(implementations[driver], encoding="utf-8")

        sequence.write_text("virtual task body(); logic = ; endtask\n", encoding="utf-8")
        issue, = run_check(1)["issues"]
        self.assertEqual(issue["check"], "syntax")
        self.assertIn(sequence.name, issue["message"])
        sequence.write_text(implementations[sequence], encoding="utf-8")

        document["interface"]["drives"] = ["missing"]
        self.write_description(spec, document)
        issue, = run_check(1)["issues"]
        self.assertIn("interface.drives references undeclared interface signals: missing", issue["message"])

    def test_agent_sequence_edits_only_refresh_the_preview(self) -> None:
        self.cli("agent", "init", "bus", "--sequence", "read")
        agent = self.project / "bus_agent"
        spec = agent / "agent.yaml"
        fill = agent / self.description(spec)["sequences"]["read"]
        fill.write_text("virtual task body();\nendtask\n", encoding="utf-8")
        preview = agent / "preview"
        generated = agent / "generated"
        package = Path("sequence/bus_seq_pkg.sv")
        before_preview = self.sources(preview)

        self.cli("agent", "generate", spec)
        self.assert_generated_contains(generated / package, "virtual task body();")
        self.assert_restored(before_preview, preview)
        before_generated = self.sources(generated)

        self.cli("agent", "sequence", "-a", spec, "write")
        self.assert_generated_contains(preview / package, "class bus_write_seq")
        self.assert_restored(before_generated, generated)
        self.cli("agent", "sequence", "-d", spec, "write")
        self.assert_restored(before_preview, preview)

        self.cli("agent", "sequence", "-d", spec, "read")
        self.assertFalse((preview / package).exists())
        self.assert_restored(before_generated, generated)
        self.cli("agent", "generate", spec)
        self.assertFalse((generated / package).exists())

    def test_invalid_agent_edits_leave_existing_files_unchanged(self) -> None:
        self.cli("agent", "init", "bus", "--sequence", "read")
        agent = self.project / "bus_agent"
        spec = agent / "agent.yaml"
        before = self.sources(agent)
        self.cli("agent", "init", "bus", error="Output directory already exists")
        self.cli("agent", "sequence", "-a", spec, "read", error="Sequence already exists")
        self.cli("agent", "sequence", "-a", spec, "invalid-name", error="valid SystemVerilog identifier")
        self.cli("agent", "sequence", "-d", spec, "missing", error="Unknown sequence")
        self.assert_restored(before, agent)

    def test_testbench_init_keeps_plan_and_emits_commented_default_preview(self) -> None:
        plan = self.write_testplan()
        original_plan = plan.read_bytes()
        bench = self.init_testbench()
        self.assertEqual(plan.read_bytes(), original_plan)
        self.assertEqual(self.description(bench), {
            "name": "design",
            "tb": {"dut": {"module": "", "filelist": ""}},
            "env": {
                "agents": {},
                "scoreboards": {"scoreboard": {"checks": "fills/scoreboard_checks.svh"}},
                "coverage": {},
            },
            "tests": {},
        })
        for example in ("# ports:", "# unconnected:", "# clock:", "# reset:", "# top_fill:",
                        "# agents:", "# protocol_checks:", "# coverage:", "# tests:"):
            with self.subTest(example=example):
                self.assert_generated_contains(bench, example)
        sources = self.project / "preview"
        self.assertEqual(self.sources(self.project / "fills"), {Path("scoreboard_checks.svh"): b""})
        self.assert_generated_contains(sources / "tb_top.sv", "DUT instantiation and wiring are pending")
        self.assert_generated_contains(sources / "env/design_scoreboard.svh", "fills/scoreboard_checks.svh")
        self.assert_generated_contains(sources / "tests/design_test_pkg.sv", "design_vseq_base.svh")
        self.assertFalse((sources / "rtl.f").exists())
        self.assertFalse((self.project / "tb").exists())
        before = self.sources(self.project)
        self.cli("testbench", "init", "other", "-o", self.project, error="Description already exists")
        self.assert_restored(before, self.project)

    def test_agent_registration_requires_an_existing_agent_description(self) -> None:
        bench = self.init_testbench()
        spec = "agents/stream_agent/agent.yaml"
        before = self.sources(self.project)
        error = "must reference an existing Agent description"
        self.cli("testbench", "agent", "-a", bench, "input_agent", "--spec", spec, error=error)
        self.assert_restored(before, self.project)

        self.cli("agent", "init", "stream", "-o", "agents/stream_agent")
        self.cli("testbench", "agent", "-a", bench, "input_agent", "--spec", spec)
        self.assertEqual(self.description(bench)["env"]["agents"], {
            "input_agent": {"spec": spec, "mode": "active"}
        })
        self.assert_generated_contains(self.project / "preview/tb_top.sv", "stream_if input_agent_bus();")

        before = self.sources(self.project)
        self.cli("testbench", "agent", "-u", bench, "input_agent", "--spec", "agents/typo_agent/agent.yaml", error=error)
        self.assert_restored(before, self.project)
        self.cli("testbench", "agent", "-u", bench, "input_agent", "--mode", "passive")
        self.assert_generated_contains(self.project / "preview/env/design_env.svh", "UVM_PASSIVE")

    def test_coverage_and_tests_sync_are_idempotent_and_preserve_fills(self) -> None:
        bench = self.init_testbench()
        self.write_testplan()
        self.sync_section("coverage", bench)
        self.sync_section("tests", bench)
        spec = self.description(bench)
        self.assertEqual(spec["env"]["coverage"]["groups"], {"transfer": "fills/coverage/transfer.svh"})
        self.assertEqual(spec["tests"], {
            "cases": {"smoke": "fills/tests/smoke_body.svh"},
            "hierarchical_sequences": "fills/tests/hierarchical_sequences.svh",
        })
        for filename in (
            "fills/coverage/transfer.svh",
            "fills/tests/smoke_body.svh",
            "fills/tests/hierarchical_sequences.svh",
        ):
            fill = self.project / filename
            self.assertEqual(fill.read_bytes(), b"")
            fill.write_bytes(b"// User implementation\n")
        before = self.sources(self.project)

        self.sync_section("coverage", bench)
        self.sync_section("tests", bench)
        self.assert_restored(before, self.project)

    def test_testbench_validation_reports_pending_ports_without_writing(self) -> None:
        bench = self.init_testbench()
        self.configure_rtl(bench)
        document = self.description(bench)
        del document["tb"]["dut"]["ports"]
        self.write_description(bench, document)
        before = self.sources(self.project)
        report = check_testbench(bench)
        self.assertEqual(asdict(report.structure), {"issues": (), "pending": ("tb.dut.ports",)})
        self.assert_restored(before, self.project)

    def test_testbench_validation_checks_configured_dut_port_mappings(self) -> None:
        bench = self.init_testbench()
        self.configure_rtl(bench)
        self.cli("agent", "init", "bus", "-o", "agents/bus_agent")
        interface = self.project / "agents/bus_agent/fills/bus_if_declarations.svh"
        interface.write_text("logic data;\n", encoding="utf-8")
        self.cli("testbench", "agent", "-a", bench, "observer", "--spec", "agents/bus_agent/agent.yaml", "--mode", "passive")
        document = self.description(bench)
        document["tb"]["dut"]["ports"] = {"observer.data": "data_o"}
        self.write_description(bench, document)
        self.assertEqual(check_testbench(bench).structure.issues, ())

        document["tb"]["dut"]["ports"] = {"observer.data": "unknown_o"}
        self.write_description(bench, document)
        issue, = check_testbench(bench).issues
        self.assertIn("unknown RTL ports: unknown_o", issue.message)
        self.assertEqual(check_testbench(bench).skeleton.issues, ())

    def test_check_testbench_uses_only_the_explicit_testplan(self) -> None:
        bench = self.init_testbench()
        local_plan = self.write_testplan()
        self.configure_rtl(bench)
        self.sync_section("coverage", bench)
        self.sync_section("tests", bench)
        explicit_plan = self.project / "selected-plan.yaml"
        local_plan.rename(explicit_plan)
        local_plan.write_text("invalid: [", encoding="utf-8")

        report = check_testbench(bench)
        self.assertEqual(report.issues, ())
        self.assertEqual(report.wired_syntax.issues, ())
        self.assertEqual(report.preview.issues, ())
        explicit_report = check_testbench(bench, testplan=explicit_plan)
        self.assertEqual(explicit_report.preview.issues, ())
        self.assertEqual(explicit_report.wired_syntax.issues, ())

    def test_check_command_reports_pending_items_and_failures_as_json(self) -> None:
        bench = self.init_testbench()
        self.configure_rtl(bench)
        document = self.description(bench)
        del document["tb"]["dut"]["ports"]
        self.write_description(bench, document)
        self.write_testplan()
        before = self.sources(self.project)

        command = [sys.executable, "-m", "ucuvmgen", "testbench", "check", str(bench)]
        result = subprocess.run(command, cwd=self.project, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stdout)
        report = json.loads(result.stdout)
        self.assertEqual(report["pending"], ["tb.dut.ports"])
        issues = report["issues"]
        self.assertTrue(issues)
        self.assertEqual({issue["check"] for issue in issues}, {"preview_wiring"})
        self.assert_restored(before, self.project)

        (self.project / "design.sv").write_text("module Design(output logic data_o); logic = ; endmodule\n")
        result = subprocess.run(command, cwd=self.project, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("syntax", {issue["check"] for issue in json.loads(result.stdout)["issues"]})

    def test_preview_check_accepts_unwired_scaffolds_and_reports_stale_sources(self) -> None:
        bench = self.init_testbench()
        testplan = self.write_testplan()
        self.configure_rtl(bench)
        document = self.description(bench)
        del document["tb"]["dut"]["ports"]
        self.write_description(bench, document)
        spec = self.project / "agents/bus_agent/agent.yaml"
        self.cli("agent", "init", "bus", "-o", spec.parent)
        self.cli("testbench", "agent", "-a", bench, "bus", "--spec", "agents/bus_agent/agent.yaml")
        self.cli("agent", "init", "external", "-o", "reused/external")
        self.cli("testbench", "agent", "-a", bench, "other", "--spec", "reused/external/agent.yaml")
        external_preview = self.project / "reused/external/preview/external_if.sv"
        external_preview.unlink()

        command = [sys.executable, "-m", "ucuvmgen", "testbench", "check", str(bench),
                   "--testplan", str(testplan)]
        result = subprocess.run(command, cwd=self.project, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(json.loads(result.stdout), {"issues": [], "pending": ["tb.dut.ports"]})

        local_preview = spec.parent / "preview/bus_agent_pkg.sv"
        local_preview.unlink()
        before = self.sources(self.project)
        result = subprocess.run(command, cwd=self.project, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stdout)
        issue, = json.loads(result.stdout)["issues"]
        self.assertEqual(issue["check"], "preview")
        self.assertIn(str(local_preview), issue["message"])
        self.assert_restored(before, self.project)
        self.cli("testbench", "agent", "-u", bench, "bus", "--mode", "active")
        self.assertTrue(local_preview.is_file())
        self.assertFalse(external_preview.exists())

        new_filelist = self.project / "new.f"
        new_filelist.write_text("design.sv\n", encoding="utf-8")
        document = self.description(bench)
        document["tb"]["dut"]["filelist"] = new_filelist.name
        self.write_description(bench, document)
        issue, = check_testbench(bench, testplan=testplan).preview.issues
        self.assertEqual(issue.check, "preview_wiring")
        self.assertIn("out of sync", issue.message)
        self.assertIn(str(self.project / "preview/rtl.f"), issue.message)

        self.cli("testbench", "agent", "-u", bench, "bus", "--mode", "active")
        self.assertEqual(check_testbench(bench, testplan=testplan).preview.issues, ())

        stale = self.project / "preview/tests/deleted.svh"
        stale.write_bytes((self.project / "preview/tb_top.sv").read_bytes())
        issue, = check_testbench(bench, testplan=testplan).preview.issues
        self.assertEqual(issue.check, "preview_implementation")
        self.assertIn("obsolete generated file", issue.message)
        self.assertIn(str(stale), issue.message)

    def test_preview_distinguishes_dut_wiring_from_top_level_vif_setup(self) -> None:
        bench = self.init_testbench()
        self.configure_rtl(bench)
        self.cli("agent", "init", "bus", "-o", "agents/bus_agent")
        interface = self.project / "agents/bus_agent/fills/bus_if_declarations.svh"
        interface.write_text("logic data;\n")
        self.cli("testbench", "agent", "-a", bench, "observer", "--spec", "agents/bus_agent/agent.yaml", "--mode", "passive")

        document = self.description(bench)
        document["tb"]["dut"]["ports"] = {"observer.data": "data_o"}
        self.write_description(bench, document)
        issue, = check_testbench(bench).preview.issues
        self.assertEqual(issue.check, "preview_wiring")
        self.assertIn("tb_top.sv", issue.message)

        top = self.project / "preview/tb_top.sv"
        top.write_text(top.read_text().replace("bus_if observer_bus();", "bus_if different_bus();"))
        issue, = check_testbench(bench).preview.issues
        self.assertEqual(issue.check, "preview")
        self.assertIn("tb_top.sv", issue.message)

    def test_full_testbench_generation_requires_a_completed_case_body(self) -> None:
        bench = self.init_testbench()
        testplan = self.write_testplan()
        self.configure_rtl(bench)
        self.sync_section("coverage", bench)
        self.sync_section("tests", bench)
        preview = self.project / "preview"
        self.assert_generated_contains(preview / "tests/smoke.svh", "fills/tests/smoke_body.svh")
        report = check_testbench(bench)
        self.assertEqual(report.issues, ())
        for result in (report.coverage, report.tests, report.test_paths):
            issue, = result.issues
            self.assertIn("requires an explicit testplan path", issue.message)
        self.assertEqual(check_testbench(bench, testplan=testplan).preview.issues, ())
        before = self.sources(preview)
        self.cli("testbench", "generate", bench, error="still needs an implementation")
        self.assert_restored(before, preview)

        (self.project / "fills/tests/smoke_body.svh").write_text(
            '$display("Completed smoke test");\n', encoding="utf-8",
        )
        self.cli("testbench", "generate", bench)
        generated = self.project / "tb"
        self.assert_generated_contains(generated / "tests/smoke.svh", '$display("Completed smoke test");')
        self.assert_generated_contains(generated / "tb_top.sv", ".data_o(dut_data_o)")
        self.assert_generated_contains(generated / "rtl.f", "/rtl.f")
        self.assert_restored(before, preview)

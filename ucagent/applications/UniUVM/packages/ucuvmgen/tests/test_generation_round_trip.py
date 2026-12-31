"""Check that reversing edits restores every generated source byte for byte."""

from copy import deepcopy

from generator_test_support import GeneratorCLITestCase


class GenerationRoundTripTest(GeneratorCLITestCase):
    def test_agent_round_trip_for_first_and_additional_sequence(self) -> None:
        for operations in ((), ("--sequence", "send")):
            with self.subTest(existing_sequence=bool(operations)):
                agent_dir = self.project / ("existing_agent" if operations else "empty_agent")
                self.cli("agent", "init", "bus", "-o", agent_dir, *operations)
                spec = agent_dir / "agent.yaml"
                sources = agent_dir / "preview"
                sequence_package = sources / "sequence/bus_seq_pkg.sv"
                if operations:
                    self.assert_generated_contains(sequence_package, "class bus_send_seq")
                else:
                    self.assertFalse(sequence_package.exists())
                original_spec = self.description(spec)
                before = self.sources(sources)

                self.cli("agent", "sequence", "-a", spec, "read")
                self.assert_generated_contains(sequence_package, "class bus_read_seq")
                fill = agent_dir / self.description(spec)["sequences"]["read"]
                implementation = b"virtual task body();\nendtask\n"
                fill.write_bytes(implementation)

                self.cli("agent", "sequence", "-d", spec, "read")
                self.assertEqual(self.description(spec), original_spec)
                self.assert_restored(before, sources)
                self.assertEqual(fill.read_bytes(), implementation)

    def test_removing_agent_restores_environment_and_dut_wiring(self) -> None:
        bench = self.init_testbench()
        sources = self.project / "preview"
        self.configure_rtl(bench)
        self.cli("agent", "init", "bus")
        agent_dir = self.project / "bus_agent"
        (agent_dir / "fills/bus_if_declarations.svh").write_text("logic data;\n", encoding="utf-8")

        self.write_testplan()
        self.sync_section("coverage", bench)
        before = self.sources(sources)
        original_spec = self.description(bench)

        self.cli("testbench", "agent", "-a", bench, "observer", "--spec", "bus_agent/agent.yaml", "--mode", "passive")
        document = self.description(bench)
        document["tb"]["dut"]["ports"]["observer.data"] = "data_o"
        self.write_description(bench, document)
        self.cli("testbench", "agent", "-u", bench, "observer", "--mode", "passive")
        self.assert_generated_contains(sources / "tb_top.sv", "assign observer_bus.data = dut_data_o;")
        self.assert_generated_contains(sources / "env/design_env.svh", "observer")
        self.assertTrue((sources / "agents/bus_agent/bus_agent_pkg.sv").is_file())

        self.cli("testbench", "agent", "-d", bench, "observer")
        self.assertEqual(self.description(bench), original_spec)
        self.assert_restored(before, sources)
        self.assertTrue((agent_dir / "agent.yaml").is_file())

    def test_removing_coverage_group_restores_sources(self) -> None:
        bench = self.init_testbench()
        plan = self.write_testplan()
        sources = self.project / "preview"
        self.sync_section("coverage", bench)
        before = self.sources(sources)
        original_spec = self.description(bench)
        original_plan = self.description(plan)
        expanded = deepcopy(original_plan)
        extra = deepcopy(expanded["covergroups"][0])
        extra["id"] = "retry"
        expanded["covergroups"].append(extra)
        self.write_description(plan, expanded)

        self.sync_section("coverage", bench)
        self.assert_generated_contains(sources / "env/design_coverage.svh", "covergroup cg_retry")
        fill = self.project / self.description(bench)["env"]["coverage"]["groups"]["retry"]
        implementation = b"cp_retry: coverpoint observed.source;\n"
        fill.write_bytes(implementation)

        self.write_description(plan, original_plan)
        self.sync_section("coverage", bench)
        self.assertEqual(self.description(bench), original_spec)
        self.assert_restored(before, sources)
        self.assertEqual(fill.read_bytes(), implementation)

    def test_removing_test_case_restores_sources(self) -> None:
        bench = self.init_testbench()
        plan = self.write_testplan()
        sources = self.project / "preview"
        self.sync_section("tests", bench)
        before = self.sources(sources)
        original_spec = self.description(bench)
        original_plan = self.description(plan)
        expanded = deepcopy(original_plan)
        cases = expanded["testpoints"][0]["cases"]
        cases.append({**cases[0], "id": "retry", "name": "重试用例"})
        self.write_description(plan, expanded)

        self.sync_section("tests", bench)
        self.assert_generated_contains(sources / "tests/design_test_pkg.sv", "tests/retry.svh")
        self.assert_generated_contains(sources / "tests/retry.svh", "class retry_test")
        fill = self.project / self.description(bench)["tests"]["cases"]["retry"]
        implementation = b'`uvm_info("RETRY", "Retry operation", UVM_LOW)\n'
        fill.write_bytes(implementation)

        self.write_description(plan, original_plan)
        self.sync_section("tests", bench)
        self.assertEqual(self.description(bench), original_spec)
        self.assert_restored(before, sources)
        self.assertEqual(fill.read_bytes(), implementation)

    def test_failed_refresh_restores_description_and_preserves_sources(self) -> None:
        bench = self.init_testbench()
        self.write_testplan()
        sources = self.project / "preview"
        occupied = sources / "env/design_coverage.svh"
        occupied.write_bytes(b"// Handwritten file\n")
        before = self.sources(sources)
        original_spec = bench.read_bytes()

        self.sync_section("coverage", bench, error="already contains a handwritten file")
        self.assertEqual(bench.read_bytes(), original_spec)
        self.assert_restored(before, sources)
        self.assertFalse((self.project / "fills/coverage/transfer.svh").exists())

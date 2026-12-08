#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import sys
import tempfile
import unittest
from unittest import mock

current_dir = os.path.dirname(os.path.abspath(__file__))
sys.path.append(os.path.abspath(os.path.join(current_dir, "..")))

from ucagent.interfaces.cli.arguments import get_args, get_override_dict
from ucagent.util.config import (
    Config,
    load_yaml_with_env_vars,
    _merge_config_file,
    WORKFLOW_APPEND_KEYS,
)


class TestConfigLoader(unittest.TestCase):
    def test_default_launch_disables_llm_suggestions(self):
        """Keep launch-time LLM pass/fail suggestions opt-in by default."""

        config_path = os.path.join(current_dir, "..", "ucagent", "setting.yaml")
        config = load_yaml_with_env_vars(config_path)
        default_env = {
            key: value
            for item in config["launch"]["default_env"]
            if isinstance(item, dict)
            for key, value in item.items()
        }

        self.assertIs(default_env["ENABLE_LLM_SUGGESTION"], False)

    def test_model_token_limits_are_optional_launch_settings(self):
        config_path = os.path.join(current_dir, "..", "ucagent", "setting.yaml")
        with mock.patch.dict(os.environ, {}, clear=True):
            defaults = load_yaml_with_env_vars(config_path)
        self.assertEqual(defaults["common"]["agent"]["conversation_summary"]["model_context_size"], 204800)
        self.assertIsNone(defaults["common"]["agent"]["openai"]["max_tokens"])

        overrides = {"OPENAI_CONTEXT_SIZE": "64000", "OPENAI_OUTPUT_SIZE": "8000"}
        with mock.patch.dict(os.environ, overrides, clear=True):
            configured = load_yaml_with_env_vars(config_path)
        self.assertEqual(configured["common"]["agent"]["conversation_summary"]["model_context_size"], 64000)
        self.assertEqual(configured["common"]["agent"]["openai"]["max_tokens"], 8000)
        launch_keys = {item if isinstance(item, str) else next(iter(item))
                       for item in configured["launch"]["default_env"]}
        self.assertTrue(overrides.keys().isdisjoint(launch_keys))

    def test_model_env_substitution_preserves_quoted_yaml_strings(self):
        config_path = os.path.join(current_dir, "..", "ucagent", "setting.yaml")
        variables = {"OPENAI_MODEL": "false", "SUB_MODEL_NAME": "on",
                     "SUB_API_KEY": 'quote" backslash\\ and\nnewline', "ENABLE_LANGFUSE": "false"}
        with mock.patch.dict(os.environ, variables, clear=True):
            config = load_yaml_with_env_vars(config_path)
        self.assertEqual(config["common"]["agent"]["openai"]["model_name"], "false")
        self.assertEqual(config["multi"]["sub"]["agent"]["connection"], {
            "model_name": "on", "api_base": "", "api_key": variables["SUB_API_KEY"],
        })
        self.assertIs(config["common"]["agent"]["langfuse"]["enable"], False)

    def test_default_write_dirs_stay_framework_generic(self):
        """The framework default grants only the output directory; simulator
        artifact write permissions belong to the test-running workflow baselines."""

        config_path = os.path.join(current_dir, "..", "ucagent", "setting.yaml")
        config = load_yaml_with_env_vars(config_path)
        self.assertEqual(config["un_write_dirs"], ["{DUT}", "{GUIDE_DOC}"])
        self.assertEqual(config["write_dirs"], ["{OUT}"])

    def test_unittest_workflows_carve_out_simulator_artifacts(self):
        """Simulator artifacts and waveform metadata stay writable inside protected DUTs."""

        workflow_dir = os.path.join(
            current_dir,
            "..",
            "ucagent",
            "applications",
            "UnitTest",
            "src",
            "unit_test",
            "workflows",
        )
        simulator_write_dirs = [
            "{OUT}", "{DUT}/**/*.vdb", "{DUT}/**/*.vdb.lock", "{DUT}/**/*.fsdb", "{DUT}/**/*.fsdb.json",
            "{DUT}/**/*.vpd", "{DUT}/**/*.usdb", "{DUT}/**/*.usdb.json",
        ]
        for name in ("unittest.yaml", "incremental.yaml", "vibe.yaml"):
            workflow_config = load_yaml_with_env_vars(os.path.join(workflow_dir, name))
            self.assertEqual(workflow_config["write_dirs"], simulator_write_dirs, name)

        framework_config = load_yaml_with_env_vars(
            os.path.join(current_dir, "..", "ucagent", "setting.yaml")
        )
        values = {"DUT": "Adder", "OUT": "out", "GUIDE_DOC": "guide_doc"}
        un_write_dirs = [entry.format(**values) for entry in framework_config["un_write_dirs"]]
        write_dirs = [entry.format(**values) for entry in simulator_write_dirs]
        from ucagent.util.file_policy import is_file_writeable

        allowed = [
            "Adder/simv.vdb",
            "Adder/simv.vdb.lock",
            "Adder/tests/cov.vdb.lock",
            "Adder/simv.vdb/snapshot/data",
            "Adder/tests/cov.vdb/history",
            "Adder/tests/wave.fsdb",
            "Adder/tests/wave.fsdb.json",
            "Adder/wave.vpd",
            "Adder/wave.usdb",
            "Adder/wave.usdb.json",
            "Adder/tests/wave.usdb",
            "Adder/tests/wave.usdb.json",
            "out/Adder_report.md",
        ]
        for path in allowed:
            ok, reason = is_file_writeable(
                path, un_write_dirs=un_write_dirs, write_dirs=write_dirs
            )
            self.assertTrue(ok, f"{path} must be writable: {reason}")
        protected = [
            "Adder/top.v",
            "Adder/tests/test_api.py",
            "Adder/simv.vdb.bak",
            "Adder/simv.vdb.lock.bak",
            "Adder/tests/cov.lock",
            "Adder/tests/wave.fsdb.old",
            "Adder/wave.vpd.json",
            "Adder/tests/wave.usdb.bak",
            "Adder/tests/wave.usdb.json.bak",
            "guide_doc/dut_test_case.md",
        ]
        for path in protected:
            ok, _ = is_file_writeable(
                path, un_write_dirs=un_write_dirs, write_dirs=write_dirs
            )
            self.assertFalse(ok, f"{path} must stay protected")

    def test_default_vdb_locks_remain_usable_after_dut_protection(self):
        """Startup protection must preserve VCS locks while keeping RTL read-only."""
        from pathlib import Path
        import fcntl
        from ucagent.util.functions import chmode_ro_by_pattern

        framework = load_yaml_with_env_vars(os.path.join(current_dir, "..", "ucagent", "setting.yaml"))
        workflow = load_yaml_with_env_vars(
            os.path.join(
                current_dir,
                "..", "ucagent", "applications", "UnitTest", "src", "unit_test",
                "workflows", "unittest.yaml",
            )
        )
        values = {"DUT": "Adder", "OUT": "out", "GUIDE_DOC": "guide_doc"}
        protected = [entry.format(**values) for entry in framework["un_write_dirs"]]
        writable = [entry.format(**values) for entry in workflow["write_dirs"]]
        with tempfile.TemporaryDirectory() as workspace:
            dut = Path(workspace) / "Adder"
            nested = dut / "tests"
            nested.mkdir(parents=True)
            locks = [dut / "Adder.vdb.lock", nested / "coverage.vdb.lock"]
            for path in locks:
                path.touch()
            rtl = dut / "Adder.v"
            rtl.write_text("module Adder; endmodule\n", encoding="utf-8")
            chmode_ro_by_pattern(workspace, protected, write_dirs=writable)
            try:
                self.assertFalse(rtl.stat().st_mode & 0o200)
                for path in locks:
                    self.assertTrue(path.stat().st_mode & 0o200)
                    with path.open("r+b") as lock:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        fcntl.flock(lock, fcntl.LOCK_UN)
                # Picker may also create its first lock after startup protection.
                with (nested / "new.vdb.lock").open("w+b") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                rtl.chmod(0o644)

    def test_default_document_path_uses_template_overwrite(self):
        config_path = os.path.join(
            current_dir,
            "..",
            "ucagent",
            "applications",
            "UnitTest",
            "src",
            "unit_test",
            "workflows",
            "unittest.yaml",
        )
        config_data = _merge_config_file(Config(), config_path, []).as_dict()

        self.assertEqual(config_data["template_overwrite"]["DOC_PATH"], "{DUT}_Doc")
        functional_stage = next(
            stage
            for stage in config_data["stage"]
            if stage["name"] == "functional_specification_analysis"
        )
        self.assertIn("{DOC_PATH}/*.md", functional_stage["reference_files"])
        line_map_stage = next(
            stage
            for stage in functional_stage["stage"]
            if stage["name"] == "functional_line_mapping_gap_analysis"
        )
        self.assertIn(
            "{DOC_PATH}/*.md",
            line_map_stage["checker"][0]["args"]["file_list"],
        )

        config = Config(config_data)
        config.update_template({"DUT": "Adder"})
        config.update_template(config.template_overwrite.as_dict())
        resolved = config.as_dict()
        resolved_functional_stage = next(
            stage
            for stage in resolved["stage"]
            if stage["name"] == "functional_specification_analysis"
        )
        self.assertIn("Adder_Doc/*.md", resolved_functional_stage["reference_files"])

        labeled_spec_path = os.path.join(
            current_dir,
            "..",
            "ucagent",
            "applications",
            "UnitTest",
            "src",
            "unit_test",
            "presets",
            "labeled_spec.yaml",
        )
        labeled_spec = load_yaml_with_env_vars(labeled_spec_path)
        self.assertIn("{DOC_PATH}/", "\n".join(labeled_spec["stage[2].task"]))
        self.assertIn(
            "{DOC_PATH}/*.md",
            labeled_spec["stage[2].checker"][1]["args"]["source_files"],
        )
        with_preset = _merge_config_file(Config(config_data), labeled_spec_path, [])
        self.assertEqual(with_preset.stage[2].name, "functional_specification_analysis")
        self.assertEqual(with_preset.stage[2].task, labeled_spec["stage[2].task"])
        self.assertEqual(with_preset.stage[2].checker[1].clss, "MustHaveCKs")

    def test_default_prompt_requires_stage_local_reference_file_reads(self):
        config_path = os.path.join(
            current_dir, "..", "ucagent", "core", "locales", "zh.yaml"
        )

        config = load_yaml_with_env_vars(config_path)
        system_prompt = config["mission"]["prompt"]["system"]

        self.assertIn("各stage相互独立", system_prompt)
        self.assertIn("逐一用`ReadTextFile`读取其`reference_files`", system_prompt)
        self.assertIn("`count=1`轻量复核", system_prompt)
        self.assertIn("`count=0`仅登记已读而不返回正文", system_prompt)

    def test_framework_layer_prompts_carry_no_workflow_domain_content(self):
        """Framework prompts stay domain-neutral; workflows teach their own marks."""

        default_path = os.path.join(
            current_dir, "..", "ucagent", "core", "locales", "zh.yaml"
        )
        system_prompt = load_yaml_with_env_vars(default_path)["mission"]["prompt"][
            "system"
        ]
        for domain_fragment in (
            "<BUG-",
            "<ROOT-",
            "<RELATED-BUGS>",
            "unhit_funct_point",
            "unhit_check_point",
        ):
            self.assertNotIn(domain_fragment, system_prompt)

        setting_path = os.path.join(current_dir, "..", "ucagent", "setting.yaml")
        refinement = load_yaml_with_env_vars(setting_path)["vmanager"][
            "llm_suggestion"
        ]
        advisor_prompts = [
            refinement["check_fail_refinement"]["system_prompt"],
            refinement["check_fail_refinement"]["suggestion_prompt"],
            refinement["check_pass_refinement"]["system_prompt"],
            refinement["check_pass_refinement"]["suggestion_prompt"],
        ]
        for prompt in advisor_prompts:
            self.assertTrue(prompt.strip())
            for domain_fragment in (
                "Device Under Test",
                "DUT",
                "verification expert",
                "functional points",
                "{DUT}",
            ):
                self.assertNotIn(domain_fragment, prompt)

    def test_workflow_pointer_appends_mission_prompts(self):
        """The workflow layer extends mission prompts; later layers replace them."""

        with tempfile.TemporaryDirectory() as temp_dir:
            framework_file = os.path.join(temp_dir, "default.yaml")
            workflow_file = os.path.join(temp_dir, "unittest.yaml")
            override_file = os.path.join(temp_dir, "override.yaml")
            with open(framework_file, "w", encoding="utf-8") as handle:
                handle.write(
                    "mission:\n"
                    "  name: framework\n"
                    "  prompt:\n"
                    "    system: |\n"
                    "      framework part\n"
                    "    tips:\n"
                    "      always: [\"generic\"]\n"
                    "      random: [\"g1\"]\n"
                )
            with open(workflow_file, "w", encoding="utf-8") as handle:
                handle.write(
                    "mission:\n"
                    "  name: workflow\n"
                    "  prompt:\n"
                    "    system: |\n"
                    "      workflow part\n"
                    "    tips:\n"
                    "      always: [\"domain\"]\n"
                    "      random: [\"d1\", \"d2\"]\n"
                )
            with open(override_file, "w", encoding="utf-8") as handle:
                handle.write(
                    "mission:\n"
                    "  prompt:\n"
                    "    system: |\n"
                    "      replacement\n"
                )

            cfg = Config()
            _merge_config_file(cfg, framework_file, [])
            _merge_config_file(
                cfg, workflow_file, [], append_keys=WORKFLOW_APPEND_KEYS
            )

            self.assertEqual(cfg.mission.name, "workflow")
            self.assertEqual(
                cfg.mission.prompt.system, "framework part\n\nworkflow part\n"
            )
            self.assertEqual(cfg.mission.prompt.tips.always, ["generic", "domain"])
            self.assertEqual(cfg.mission.prompt.tips.random, ["g1", "d1", "d2"])

            _merge_config_file(cfg, override_file, [])
            self.assertEqual(cfg.mission.prompt.system, "replacement\n")

    def test_workflow_includes_preserve_framework_prompts_once(self):
        """Included workflows extend the framework once while retaining local overrides."""
        with tempfile.TemporaryDirectory() as temp_dir:
            base_file = os.path.join(temp_dir, "base.yaml")
            child_file = os.path.join(temp_dir, "child.yaml")
            with open(base_file, "w", encoding="utf-8") as handle:
                handle.write("mission:\n  prompt:\n    system: domain\n    tips:\n      always: [domain]\n")
            for override in (False, True):
                with self.subTest(override=override):
                    with open(child_file, "w", encoding="utf-8") as handle:
                        handle.write("include: base.yaml\n")
                        if override:
                            handle.write("mission:\n  prompt:\n    system: child\n    tips:\n      always: [child]\n")
                    cfg = Config({"mission": {"prompt": {"system": "framework", "tips": {"always": ["framework"]}}}})
                    loaded = []
                    _merge_config_file(cfg, child_file, loaded, append_keys=WORKFLOW_APPEND_KEYS)
                    expected = "child" if override else "domain"
                    self.assertEqual(cfg.mission.prompt.system, f"framework\n\n{expected}\n")
                    self.assertEqual(cfg.mission.prompt.tips.always, ["framework", expected])
                    _merge_config_file(cfg, child_file, loaded, append_keys=WORKFLOW_APPEND_KEYS)
                    self.assertEqual(cfg.mission.prompt.system, f"framework\n\n{expected}\n")
                    self.assertEqual(cfg.mission.prompt.tips.always, ["framework", expected])

    def test_load_yaml_with_negated_bool_scalars(self):
        yaml_content = """
plain_true: true
not_true: not true
minus_false: -false
list_values:
  - not false
  - -true
plain_text: not enabled
"""
        with tempfile.NamedTemporaryFile('w', suffix='.yaml', delete=False, encoding='utf-8') as handle:
            handle.write(yaml_content)
            yaml_path = handle.name

        try:
            data = load_yaml_with_env_vars(yaml_path)
        finally:
            os.unlink(yaml_path)

        self.assertIs(data['plain_true'], True)
        self.assertIs(data['not_true'], False)
        self.assertIs(data['minus_false'], True)
        self.assertEqual(data['list_values'], [True, False])
        self.assertEqual(data['plain_text'], 'not enabled')

    def test_nested_dotted_config_paths_are_resolved_from_current_node(self):
        cfg = Config({
            "launch": {
                "default_args": {
                    "launch_mode": ["process"],
                },
            },
        })

        cfg.set_value("launch.default_args.launch_mode", "docker_swarm")

        self.assertEqual(cfg.get_value("launch.default_args.launch_mode"), "docker_swarm")

    def test_repeated_cli_overrides_keep_order(self):
        argv = [
            "ucagent.py",
            "--as-master",
            "--override",
            "launch.default_args.launch_mode='docker_swarm'",
            "--override",
            "launch.cluster.image='123123123'",
        ]

        with mock.patch("sys.argv", argv):
            args = get_args()

        self.assertEqual(
            args.override,
            [
                {"launch.default_args.launch_mode": "docker_swarm"},
                {"launch.cluster.image": "123123123"},
            ],
        )

    def test_repeated_keys_in_one_override_return_multiple_dicts(self):
        override = get_override_dict("a.b=+x,a.b=+y,c.d=True")

        self.assertEqual(
            override,
            [
                {"a.b": "+x"},
                {"a.b": "+y"},
                {"c.d": True},
            ],
        )

    def test_repeated_keys_across_cli_overrides_keep_order(self):
        argv = [
            "ucagent.py",
            "--as-master",
            "--override",
            "a.b=x",
            "--override",
            "a.b=",
        ]

        with mock.patch("sys.argv", argv):
            args = get_args()

        self.assertEqual(args.override, [{"a.b": "x"}, {"a.b": ""}])

    def test_set_values_applies_override_list_in_order(self):
        cfg = Config({
            "a": {
                "b": [],
            },
        })

        cfg.set_values([
            {"a.b": "+x"},
            {"a.b": "+y"},
        ])

        self.assertEqual(cfg.get_value("a.b"), ["x", "y"])

    def test_override_replaces_list_item_by_index(self):
        cfg = Config({
            "a": {
                "b": {
                    "c": ["zero", "one", "two"],
                },
            },
        })

        cfg.set_value("a.b.c[1]", "updated")

        self.assertEqual(cfg.get_value("a.b.c"), ["zero", "updated", "two"])

    def test_override_replaces_list_range(self):
        cfg = Config({
            "a": {
                "b": {
                    "c": ["zero", "one", "two", "three"],
                },
            },
        })

        cfg.set_value("a.b.c[1:2]", "updated")

        self.assertEqual(cfg.get_value("a.b.c"), ["zero", "updated", "updated", "three"])

    def test_override_inserts_list_item_with_zero_size(self):
        cfg = Config({
            "a": {
                "b": {
                    "c": ["zero", "two"],
                },
            },
        })

        cfg.set_value("a.b.c[1:0]", "one")
        cfg.set_value("a.b.c[-1:0]", "before_two")

        self.assertEqual(cfg.get_value("a.b.c"), ["zero", "one", "before_two", "two"])

    def test_override_deletes_list_items(self):
        cfg = Config({
            "a": {
                "b": {
                    "c": ["zero", "one", "two", "three", "four", "five", "six"],
                },
            },
        })

        cfg.set_values([
            {"a.b.c[-1]": "@delete"},
            {"a.b.c[5]": "@delete"},
            {"a.b.c[1:2]": "@delete"},
        ])

        self.assertEqual(cfg.get_value("a.b.c"), ["zero", "three", "four"])

    def test_override_deletes_config_attribute(self):
        cfg = Config({
            "a": {
                "b": {
                    "c": 1,
                    "d": 2,
                },
            },
        })

        cfg.set_value("a.b.c", "@delete")

        self.assertFalse(cfg.get_value("a.b").has_attr("c"))
        self.assertEqual(cfg.as_dict(), {"a": {"b": {"d": 2}}})

    def test_override_deletes_entire_list_attribute(self):
        cfg = Config({
            "a": {
                "b": {
                    "c": ["zero", "one"],
                    "d": "keep",
                },
            },
        })

        cfg.set_value("a.b.c", "@delete")

        self.assertFalse(cfg.get_value("a.b").has_attr("c"))
        self.assertEqual(cfg.as_dict(), {"a": {"b": {"d": "keep"}}})

    def test_override_updates_nested_config_in_list(self):
        cfg = Config({
            "a": {
                "b": {
                    "c": [
                        {"x": {"y": 0}},
                        {"x": {"y": 1}},
                    ],
                },
            },
        })

        cfg.set_value("a.b.c[-1].x.y", 2)

        self.assertEqual(cfg.get_value("a.b.c")[-1].x.y, 2)
        self.assertEqual(cfg.as_dict()["a"]["b"]["c"][-1]["x"]["y"], 2)

    def test_override_inserts_dict_as_config_list_item(self):
        cfg = Config({
            "a": {
                "b": {
                    "c": [],
                },
            },
        })

        cfg.set_value("a.b.c[0:0]", {"x": {"y": 1}})
        cfg.set_value("a.b.c[0].x.y", 2)

        self.assertEqual(cfg.as_dict()["a"]["b"]["c"], [{"x": {"y": 2}}])

    def test_override_uses_at_delete_only_as_reserved_directive(self):
        cfg = Config({
            "a": {
                "b": {
                    "c": ["keep"],
                    "literal": "",
                },
            },
        })

        cfg.set_value("a.b.literal", "@@delete")
        cfg.set_value("a.b.c[0]", "@@delete")

        self.assertEqual(cfg.get_value("a.b.literal"), "@delete")
        self.assertEqual(cfg.get_value("a.b.c"), ["@delete"])

    def test_override_rejects_unescaped_at_in_value(self):
        cfg = Config({
            "a": {
                "b": "",
            },
        })

        with self.assertRaises(ValueError):
            cfg.set_value("a.b", "email@example.com")

    def test_override_decodes_base64_directive(self):
        cfg = Config({
            "a": {
                "b": "",
            },
        })

        cfg.set_value("a.b", "@base64:aGVsbG9AZXhhbXBsZS5jb20=")

        self.assertEqual(cfg.get_value("a.b"), "hello@example.com")

    def test_override_rejects_legacy_base64_prefix(self):
        cfg = Config({
            "a": {
                "b": "",
            },
        })

        with self.assertRaises(ValueError):
            cfg.set_value("a.b", "base64@aGVsbG8=")

    def test_override_accepts_unquoted_base64_directive_with_padding(self):
        override = get_override_dict(
            "common.agent.backend.codex.args.cfg_bash_cmd=@base64:K2VjaG8ge3siT1BFTkFJX0FQSV9LRVkiOntPUEVOQUlfQVBJX0tFWX19fSA+IH4vLmNvZGV4L2F1dGguanNvbg=="
        )

        self.assertEqual(
            override["common.agent.backend.codex.args.cfg_bash_cmd"],
            "@base64:K2VjaG8ge3siT1BFTkFJX0FQSV9LRVkiOntPUEVOQUlfQVBJX0tFWX19fSA+IH4vLmNvZGV4L2F1dGguanNvbg==",
        )

    def test_override_still_parses_literal_values(self):
        override = get_override_dict("a.b=123,c.d=True,e.f=['x']")

        self.assertEqual(override["a.b"], 123)
        self.assertIs(override["c.d"], True)
        self.assertEqual(override["e.f"], ["x"])

    def test_yaml_include_merges_in_order_and_applies_list_operations(self):
        config_dir = os.path.join(current_dir, "test_data", "configs")
        cfg = Config()
        loaded_configs = []

        _merge_config_file(cfg, os.path.join(config_dir, "new.yaml"), loaded_configs)

        self.assertEqual(
            cfg.as_dict(),
            {
                "app": {
                    "name": "base",
                    "include": "literal-app-include",
                    "title": "final-title",
                    "items": ["start", "zero", "one-updated", "inserted-before-two", "two"],
                    "nested": [
                        {
                            "name": "beta",
                            "tags": ["purple", "navy"],
                        }
                    ],
                },
            },
        )
        self.assertNotIn("include", cfg.as_dict())
        self.assertEqual(cfg.get_value("app.include"), "literal-app-include")
        self.assertEqual(
            [os.path.basename(path) for path in loaded_configs],
            ["base.yaml", "extra.yaml", "new.yaml"],
        )

    def test_yaml_include_supports_absolute_paths_and_cwd_fallback(self):
        old_cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as temp_dir:
            configs_dir = os.path.join(temp_dir, "configs")
            os.makedirs(configs_dir, exist_ok=True)

            cwd_include_file = os.path.join(temp_dir, "shared.yaml")
            with open(cwd_include_file, "w", encoding="utf-8") as handle:
                handle.write(
                    "from_cwd:\n"
                    "  value: cwd\n"
                )

            absolute_include_file = os.path.join(temp_dir, "absolute.yaml")
            with open(absolute_include_file, "w", encoding="utf-8") as handle:
                handle.write(
                    "from_absolute:\n"
                    "  value: absolute\n"
                )

            target_file = os.path.join(configs_dir, "main.yaml")
            with open(target_file, "w", encoding="utf-8") as handle:
                handle.write(
                    "include:\n"
                    "  - shared.yaml\n"
                    f"  - {absolute_include_file}\n"
                    "from_main:\n"
                    "  value: main\n"
                )

            os.chdir(temp_dir)
            try:
                cfg = Config()
                loaded_configs = []
                _merge_config_file(cfg, target_file, loaded_configs)
            finally:
                os.chdir(old_cwd)

        self.assertEqual(
            cfg.as_dict(),
            {
                "from_cwd": {"value": "cwd"},
                "from_absolute": {"value": "absolute"},
                "from_main": {"value": "main"},
            },
        )
        self.assertEqual(
            [os.path.basename(path) for path in loaded_configs],
            ["shared.yaml", "absolute.yaml", "main.yaml"],
        )

    def test_yaml_merge_keeps_dotted_literal_keys_when_not_override_paths(self):
        cfg = Config({
            "render_files": {
                "{ASSETS}/config_claude.yaml": "{CWD}/settings.json",
            },
        })

        cfg.merge_from_dict({
            "render_files": {
                "{ASSETS}/config_claude.yaml": "{CWD}/custom.json",
                "{ASSETS}/mcp_new.json": "{CWD}/new.json",
            },
        })

        self.assertEqual(
            cfg.as_dict()["render_files"],
            {
                "{ASSETS}/config_claude.yaml": "{CWD}/custom.json",
                "{ASSETS}/mcp_new.json": "{CWD}/new.json",
            },
        )


if __name__ == '__main__':
    unittest.main()

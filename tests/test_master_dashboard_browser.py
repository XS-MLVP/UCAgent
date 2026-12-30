"""Exercise the Master Dashboard's active and superseded tab lifetimes."""

import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from runtime_requirements import launch_browser
from ucagent.interfaces.server.api_master import MasterApiServer
from ucagent.util.config import Config


def _browser(playwright):
    kind = os.environ.get("UCAGENT_TEST_BROWSER", "webkit")
    options = {}
    if kind == "chromium" and os.environ.get("CHROMIUM_EXECUTABLE"):
        options["executable_path"] = os.environ["CHROMIUM_EXECUTABLE"]
    return launch_browser(playwright, kind, **options)


@pytest.mark.skipif(os.environ.get("UCAGENT_RUN_MASTER_DASHBOARD_BROWSER_TESTS") != "1",
                    reason="Requires opt-in Playwright browsers")
def test_superseded_dashboard_stops_network_activity(tmp_path):
    """Cancel a pending refresh and suppress polling until the old tab is reactivated."""
    playwright_api = pytest.importorskip("playwright.sync_api")
    expect = playwright_api.expect
    master = MasterApiServer(
        workspace=str(tmp_path), host="127.0.0.1", port=0, sock="",
        cfg=Config({'management': {'file_browser_roots': []}}).freeze(),
    )

    def is_agent_list(exchange):
        """Match the Dashboard's list refresh independently of filters."""
        return urlsplit(exchange.url).path == "/api/dashboard"

    def is_metadata(exchange):
        """Match the shared footer's separate polling request."""
        return urlsplit(exchange.url).path == "/api/ui-meta"

    try:
        ok, message = master.start()
        assert ok, message
        with playwright_api.sync_playwright() as playwright:
            browser = _browser(playwright)
            context = browser.new_context()
            context.set_default_timeout(5000)
            try:
                old_tab = context.new_page()
                old_tab.clock.install()
                old_tab.goto(master.url())
                expect(old_tab.get_by_text("No managed tasks found.")).to_be_visible()
                expect(old_tab.locator("#uc-shell-footer")).to_contain_text("Uptime")

                # Exercise browser restoration before the next tab announces itself.
                old_tab.evaluate("""() => {
                    window.dispatchEvent(new PageTransitionEvent('pagehide', {persisted: true}));
                    window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}));
                }""")

                # Hold both pollers' requests while the new tab takes over.
                old_tab.route("**/api/dashboard?**", lambda route: None)
                old_tab.route("**/api/ui-meta", lambda route: None)
                with old_tab.expect_request(is_agent_list):
                    old_tab.get_by_role("button", name="⟳ Refresh").click()
                with old_tab.expect_request(is_metadata):
                    old_tab.clock.run_for(30_000)

                active_tab = context.new_page()
                with (old_tab.expect_event("requestfailed", predicate=is_agent_list),
                      old_tab.expect_event("requestfailed", predicate=is_metadata)):
                    active_tab.goto(master.url())
                overlay = old_tab.get_by_role("dialog", name="Dashboard opened in another tab", exact=False)
                expect(overlay).to_be_visible()
                expect(old_tab.locator("header")).to_have_attribute("inert", "")
                expect(active_tab.get_by_text("No managed tasks found.")).to_be_visible()

                old_requests = []
                old_tab.on("request", lambda request: old_requests.append(request.url))
                old_tab.clock.run_for(31_000)
                old_tab.evaluate("refreshNow()")
                assert old_requests == []

                # Playwright controls the clock for the whole context. The other
                # tab's 31 s advance may have left a live dashboard request in flight.
                active_tab.wait_for_function("() => document.getElementById('countdown').textContent !== '0'")
                with active_tab.expect_response(is_agent_list) as refresh:
                    active_tab.clock.run_for(5000)
                assert refresh.value.ok

                old_tab.unroute("**/api/dashboard?**")
                old_tab.unroute("**/api/ui-meta")
                with old_tab.expect_response(is_agent_list) as reactivated:
                    overlay.get_by_role("button", name="Reactivate this tab").click()
                assert reactivated.value.ok
                expect(overlay).to_have_count(0)
                expect(active_tab.get_by_role(
                    "dialog", name="Dashboard opened in another tab", exact=False
                )).to_be_visible()
            finally:
                context.close()
                browser.close()
    finally:
        master.stop()


@pytest.mark.skipif(os.environ.get("UCAGENT_RUN_MASTER_DASHBOARD_BROWSER_TESTS") != "1",
                    reason="Requires opt-in Playwright browsers")
def test_task_actions_remain_reachable_across_layouts(tmp_path):
    """Keep queue and execution actions visible at the table edge on common laptop displays."""
    playwright_api = pytest.importorskip("playwright.sync_api")
    expect = playwright_api.expect
    master = MasterApiServer(
        workspace=str(tmp_path), host="127.0.0.1", port=0, sock="",
        cfg=Config({'management': {'file_browser_roots': []}}).freeze(),
    )

    def task_page(route):
        """Supply a wide running row and a waiting row from a later queue page."""
        waiting = "status=waiting" in route.request.url
        task = {"task_id": "task-101" if waiting else "task-1", "client_id": "a" * 32,
                "display_name": "Example verification task", "created_at": 1700000000, "pid": 123456,
                "dut_name": "TopLevelModule", "process_status": "waiting" if waiting else "running",
                "submission_source": "cli", "agent_mode": "multi", "workflow": "sample:verify",
                "resources": ["simulator"], "evidence_status": "reported",
                "queue_position": 101 if waiting else None, "actions": {"cancel": True} if waiting else {"connect": "/cmd/", "stop": True}}
        route.fulfill(json={"tasks": [task], "total_count": 102, "waiting_count": 101, "has_more": False})

    try:
        ok, message = master.start()
        assert ok, message
        with playwright_api.sync_playwright() as playwright:
            browser = _browser(playwright)
            try:
                page = browser.new_page()
                page.route("**/api/tasks?**", task_page)
                page.goto(master.url().rstrip("/") + "/task/")
                toggle = page.locator("#show-delete-controls")
                cancel = page.get_by_role("button", name="Cancel", exact=True)
                stop = page.get_by_role("button", name="Stop", exact=True)
                expect(page.locator(".queue-pos")).to_have_text("#101")
                summary = page.locator("#task-task-1")
                expect(summary).to_contain_text("cli · multi · sample:verify")
                expect(summary).to_contain_text("Resources simulator")
                expect(summary).to_contain_text("Evidence reported")
                expect(cancel).to_have_count(0)
                expect(stop).to_have_count(0)
                assert toggle.bounding_box()["width"] > 0
                toggle.check()
                expect(cancel).to_be_visible()
                expect(stop).to_be_visible()
                for width in (1280, 1366, 1440, 1450, 1536, 1920):
                    page.set_viewport_size({"width": width, "height": 900})
                    for action in (page.locator("#task-rows .actions a"), stop):
                        assert action.evaluate("""element => {
                            const box = element.getBoundingClientRect();
                            const table = element.closest('.table-wrap').getBoundingClientRect();
                            return box.left >= table.left && box.right <= Math.min(table.right, innerWidth)
                                && element.contains(document.elementFromPoint(box.x + box.width/2, box.y + box.height/2));
                        }"""), width
                toggle.uncheck()
                expect(cancel).to_have_count(0)
                expect(stop).to_have_count(0)
            finally:
                browser.close()
    finally:
        master.stop()


@pytest.mark.skipif(os.environ.get("UCAGENT_RUN_MASTER_DASHBOARD_BROWSER_TESTS") != "1",
                    reason="Requires opt-in Playwright browsers")
def test_existing_launch_choices_and_lost_receipt(tmp_path):
    """Exercise role-specific form inputs, stale reads, stage confirmation and request replay."""
    from urllib.parse import parse_qs
    import re

    playwright_api = pytest.importorskip("playwright.sync_api")
    expect = playwright_api.expect
    master = MasterApiServer(workspace=str(tmp_path), host="127.0.0.1", port=0, sock="",
                             cfg=Config({'management': {'file_browser_roots': []}}).freeze())
    writes, delayed, errors = [], [], []
    rows = [{"task_id": "task-" + str(index), "client_id": "run-" + str(index),
             "agent_role": "super" if index in (2, 3) else "single",
             "evidence_status": "accepted" if index == 2 else "missing",
             "process_status": "stopped", "stages": [{"title": "Verify", "index": 0}]}
            for index in range(1, 7)]

    def status(route):
        key = parse_qs(urlsplit(route.request.url).query)["task_id"][0]
        task = next(row for row in rows if row["task_id"] == key)
        data = {"task": task, "task_id": key, "workspace_id": key, "ucagent_info": {"stage_index": 0},
                "workspace": {"agent_role": task["agent_role"], "workspace_dir": str(tmp_path / key)},
                "resume": {"stage_choices": [0], "stage_required": key == "task-2", "settings": {"max_subs": 5}},
                "can_relaunch": key not in {"task-4", "task-6"}, "can_retry_preparation": key == "task-4",
                "message": "Restore the original directory." if key == "task-6" else ""}
        if key == "task-5":
            delayed.append((route, data))
        else:
            route.fulfill(json={"data": data})

    def submit(route):
        body = route.request.post_data_json
        writes.append(body)
        if len(writes) == 1:
            route.abort()
            return
        route.fulfill(json={"status": "ok", "task": {"task_id": body["task_id"], "client_id": "next",
                      "submission_key": body["submission_key"], "process_status": "waiting"}})

    try:
        assert master.start()[0]
        with playwright_api.sync_playwright() as playwright:
            browser = _browser(playwright)
            try:
                page = browser.new_page(viewport={"width": 390, "height": 850})
                page.set_default_timeout(5000)
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.route("**/api/tasks?**", lambda route: route.fulfill(json={"tasks": rows, "management_root": str(tmp_path)}))
                page.route("**/api/relaunch/status?**", status)
                page.route("**/api/relaunch", submit)
                page.goto(master.url().rstrip("/") + "/launch/?action=resume&task_id=task-2"
                          "&expected_client_id=run-2&force_stage_index=0&instruction=ignored")
                button, result = page.locator("#existing-submit"), page.locator("#existing-result")
                chooser = page.locator("#existing-list")
                actions = page.get_by_role("navigation", name="Launch action")
                new = actions.get_by_role("button", name="New Task", exact=True)
                resume = actions.get_by_role("button", name="Resume Task", exact=True)
                expect(new).to_have_attribute("aria-pressed", "false")
                expect(resume).to_have_attribute("aria-pressed", "true")
                expect(page.get_by_role("heading", name="Resume Task", exact=True)).to_be_visible()
                expect(button).to_have_text("Resume Task")
                expect(button).to_be_enabled()
                assert "instruction" not in page.url
                expect(page.locator("#resume-backend")).to_be_hidden()
                expect(page.locator("#resume-config")).to_be_hidden()
                new.click()
                expect(button).to_be_hidden()
                resume.click()
                expect(button).to_be_visible()
                assert not writes
                expect(page.locator("#resume-stage")).to_have_value("0")
                expect(page.locator("#resume-instruction")).to_have_value("")
                page.locator("#resume-advanced summary").click()
                expect(page.locator("#resume-backend")).to_be_visible()
                expect(page.locator('[data-option="max_subs"]')).to_have_attribute("placeholder", "5")
                page.locator("#resume-stage").fill("")
                button.click()
                expect(result).to_contain_text("Select a stage")
                page.locator("#resume-stage").fill("0")
                page.locator("#resume-instruction").fill("Repeat stage zero")
                page.once("dialog", lambda dialog: dialog.dismiss())
                button.click()
                assert not writes
                page.on("dialog", lambda dialog: dialog.accept())
                button.click()
                expect(result).to_contain_text("No receipt")
                button.click()
                expect(result).to_contain_text("next")
                expect(button).to_be_disabled()
                assert len(writes) == 2 and writes[0] == writes[1]
                key = writes[0]["submission_key"]
                assert re.fullmatch("[a-f0-9]{32}", key)
                assert writes[0] == {"task_id": "task-2", "workspace_id": "task-2", "expected_client_id": "run-2",
                                     "force_stage_index": 0, "instruction": "Repeat stage zero", "submission_key": key}
                chooser.select_option("task-3")
                expect(page.locator("#existing-note")).to_contain_text("resets that stage")
                expect(page.locator("#resume-stage")).to_be_visible()
                expect(page.locator("#resume-instruction")).to_have_value("")
                chooser.select_option("task-4")
                expect(page.locator("#existing-note")).to_contain_text("Execution will start after preparation")
                expect(page.locator("#existing-options")).to_be_hidden()
                expect(button).to_have_text("Retry preparation")
                button.click()
                expect(result).to_contain_text("next")
                assert writes[-1] == {"task_id": "task-4", "workspace_id": "task-4", "expected_client_id": "run-4",
                                      "retry_preparation": True, "submission_key": writes[-1]["submission_key"]}
                assert writes[-1]["submission_key"] != key
                chooser.select_option("task-6")
                expect(result).to_contain_text("Restore the original directory")
                expect(button).to_be_disabled()
                assert parse_qs(urlsplit(page.url).query)["task_id"] == ["task-6"]
                page.locator("#existing-id").fill("task-1")
                expect(page).to_have_url(re.compile(r"/launch/\?action=existing$"))
                page.locator("#existing-review").click()
                expect(button).to_be_enabled()
                expect(chooser).to_have_value("task-1")
                chooser.select_option("")
                expect(button).to_be_disabled()
                expect(page).to_have_url(re.compile(r"/launch/\?action=existing$"))
                with page.expect_request("**/api/relaunch/status?task_id=task-5"):
                    chooser.select_option("task-5")
                chooser.select_option("task-1")
                expect(page.locator("#existing-summary")).to_contain_text("run-1")
                route, data = delayed.pop()
                route.fulfill(json={"data": data})
                page.locator("#resume-backend").fill("langchain")
                page.locator("#resume-config").fill("cfg.yaml")
                expect(page.locator("#resume-instruction")).to_be_hidden()
                button.click()
                expect(result).to_contain_text("next")
                assert len(writes) == 4
                assert writes[-1] == {"task_id": "task-1", "workspace_id": "task-1", "expected_client_id": "run-1",
                                      "backend": "langchain", "config": "cfg.yaml", "submission_key": writes[-1]["submission_key"]}
                assert not errors
            finally:
                browser.close()
    finally:
        master.stop()


@pytest.mark.skipif(os.environ.get("UCAGENT_RUN_MASTER_DASHBOARD_BROWSER_TESTS") != "1",
                    reason="Requires opt-in Playwright browsers")
def test_launch_draft_and_exact_receipt(tmp_path):
    """Exercise the real form against delayed admission and deterministic directory and task data."""
    from urllib.parse import parse_qs

    playwright = pytest.importorskip("playwright.sync_api")
    expect = playwright.expect
    master = MasterApiServer(workspace=str(tmp_path), host="127.0.0.1", port=0, sock="",
                             cfg=Config({'management': {'file_browser_roots': []}}).freeze())
    root = dict(id="examples", name="examples", path="/examples")
    workflow = dict(workflow="demo:verify", source_categories={"main": "Main RTL", "doc": "Requirement"},
                    source_suffixes={"main": [".v"], "doc": [".md"]}, required_source_categories=["main", "doc"])
    defaults = dict(backend="local", output="from-project", config=str(tmp_path / "config.yaml"), loop=False)
    backends = dict(defaults=defaults, backend_options=[dict(value="local"), dict(value="other")])
    config = dict(**backends, management_root=str(tmp_path), default_args={"web_console": "localhost:9000"},
                  task_options=["loop", "web_console", "skip"], default_launch_mode="process",
                  launch_modes=[dict(value="process", enabled=True)])
    catalog = {"config": config, "workflows": dict(default_workflow="demo:verify", workflows=[workflow],
               profiles=["standard"]), "file-roots": {"roots": [root]}, "backends": backends,
               "env-preview": {"items": [dict(key="API_TOKEN", masked=True, present="yes")]}}
    previews, submissions, errors = [], [], []
    task = dict(task_id="task-42", client_id="run-1", process_status="failed", error="Preparation failed",
                progress=dict(state="preparation_failed", terminal=True))

    def launch(route):
        request = route.request
        url = urlsplit(request.url)
        name = url.path.split("/")[-1]
        if name == "files":
            path = parse_qs(url.query).get("path", [""])[0]
            folders = {"": ["Adder", "Other"], "Adder": ["docs"]}
            files = {"Adder": ["Adder.v", "setup.yaml"], "Adder/docs": ["README.md"]}
            entries = lambda names: [dict(name=n, path="/".join(filter(None, (path, n))), size=123) for n in names]
            route.fulfill(json=dict(root=root, path=path, dirs=entries(folders.get(path, [])),
                                    files=entries(files.get(path, []))))
        elif name == "preview":
            previews.append(request.post_data_json)
            route.fulfill(json=dict(command="ucagent run", effective=dict(backend="local", output="from-project")))
        elif name == "start":
            submissions.append(route)
        else:
            route.fulfill(json=catalog[name])

    try:
        assert master.start()[0]
        with playwright.sync_playwright() as pw:
            browser = _browser(pw)
            try:
                page = browser.new_page(viewport={"width": 1440, "height": 900})
                page.set_default_timeout(6000)
                page.on("pageerror", lambda error: errors.append(str(error)))
                # Model a cached script at the unversioned URL. A fresh tab alone hides upgrade bugs.
                page.route("**/static/share/launch.js", lambda route: route.fulfill(
                    content_type="text/javascript", body="window.staleLaunchScript = true;"
                ))
                page.route("**/api/launch/**", launch)
                page.route("**/api/task/task-42?*", lambda route: route.fulfill(json={"task": task}))
                page.goto(master.url().rstrip("/") + "/launch/")
                assert not page.evaluate("window.staleLaunchScript")
                expect(page.locator("#directory")).to_be_hidden()
                expect(page.locator("#dynamic-launch-settings details[open]")).to_have_count(0)
                page.locator(".dir-row", has_text="Adder").click()
                page.locator('[data-file-path="Adder/Adder.v"]').check()
                page.locator("#folders").click()
                expect(page.locator("#browse-dirs")).to_contain_text("Other")
                page.locator(".dir-row", has_text="docs").click()
                page.locator('[data-file-path="Adder/docs/README.md"]').check()
                page.locator("#selected-toggle").click()
                expect(page.locator("#selected-files-table")).to_contain_text("docs/README.md")
                expect(page.locator("[data-file-category]")).to_have_count(2)
                page.locator("#browse-search").fill("adder.v")
                expect(page.locator("[data-file-category]")).to_have_count(1)
                page.locator("#browse-search").fill("")
                expect(page.locator("#launch")).to_be_enabled()
                assert previews[-1]["backend"] == previews[-1]["config"] == previews[-1]["output"] == ""
                assert previews[-1]["launch_options"] == previews[-1]["env"] == "{}"
                expect(page.locator("#dynamic-launch-settings details")).to_have_count(5)
                expect(page.locator("#backend option:checked")).to_have_text("local")
                expect(page.locator("#config")).to_have_value("config.yaml")
                expect(page.locator("#config")).to_have_attribute("title", str(tmp_path / "config.yaml"))
                expect(page.locator("#output")).to_have_value("from-project")
                page.locator("#backend").select_option("other")
                expect(page.locator("#launch")).to_be_enabled()
                assert previews[-1]["backend"] == "other"
                page.locator("#backend").select_option("")
                expect(page.locator("#launch")).to_be_enabled()
                assert previews[-1]["backend"] == ""
                page.locator("#service-options summary").click()
                address = page.locator("#launch-address-web_console")
                expect(address).to_have_value("localhost:9000")
                address.fill("localhost:9001")
                expect(page.locator("#launch")).to_be_enabled()
                assert json.loads(previews[-1]["launch_options"]) == {"web_console": "localhost:9001"}
                page.locator('[data-launch-key="web_console"]').select_option("")
                expect(address).to_have_value("localhost:9000")
                page.locator("#service-options summary").click()
                page.locator("#advanced-options summary").click()
                page.locator("#workflow-settings").fill("[]")
                expect(page.locator("#advanced-error")).to_contain_text("object")
                expect(page.locator("#launch")).to_be_disabled()
                page.locator("#workflow-settings").fill("{}")
                page.locator("#advanced-options summary").click()
                page.locator("#environment-options summary").click()
                page.locator('[data-env-field="value"]').fill("test-value")
                expect(page.locator("#launch")).to_be_enabled()
                assert json.loads(previews[-1]["env"]) == {"API_TOKEN": "test-value"}
                page.locator("#environment-options summary").click()
                page.locator("#output").fill("custom")
                page.locator("#output").clear()
                page.locator("#output").blur()
                expect(page.locator("#output")).to_have_value("from-project")
                page.locator("#output").fill("custom")
                page.locator("#agent-options summary").click()
                page.locator('[data-launch-key="loop"]').select_option("false")
                expect(page.locator("#launch")).to_be_enabled()
                assert previews[-1]["output"] == "custom" and previews[-1]["launch_options"] == '{"loop":false}'
                page.locator("#reset-settings").click()
                expect(page.locator("#launch")).to_be_enabled()
                assert previews[-1]["output"] == "" and previews[-1]["launch_options"] == "{}"
                assert previews[-1]["env"] == "{}"
                assert json.loads(previews[-1]["source_files"]) == ["Adder.v", "docs/README.md"]
                page.locator("#agent-options summary").click()
                for width, height in ((390, 844), (1366, 768), (1440, 900)):
                    page.set_viewport_size(dict(width=width, height=height))
                    assert page.evaluate("document.documentElement.scrollWidth") == width
                    left = page.locator(".workflow").bounding_box()
                    right = page.locator("#settings-title").bounding_box()
                    if width > 1000:
                        assert left["x"] + left["width"] < right["x"]
                        button = page.locator("#launch").bounding_box()
                        assert button["y"] + button["height"] <= height
                    else:
                        assert right["y"] > left["y"] + left["height"]
                with page.expect_request("**/api/launch/start"):
                    page.locator("#launch").dblclick()
                expect(page.locator("#launch")).to_be_disabled()
                expect(page.locator("#launch")).to_have_text("Launching…")
                assert len(submissions) == 1
                submissions[0].fulfill(json=dict(status="failed", task=task))
                expect(page.locator("#task-status")).to_have_text("Preparation failed")
                expect(page.locator("#open-task")).to_have_attribute(
                    "href", "/task/?task_id=task-42&expected_client_id=run-1")
                page.locator("#new-tab").click()
                expect(page.locator("#launch")).to_be_hidden()
                page.reload()
                expect(page.locator("#task-status")).to_have_text("Preparation failed")
                assert "API_TOKEN" not in page.evaluate("JSON.stringify(sessionStorage)")
                page.locator("#create-another").click()
                expect(page.locator("#launch")).to_be_visible()
                expect(page.locator(".dir-row")).to_have_count(2)
                assert len(submissions) == 1 and not errors
            finally:
                browser.close()
    finally:
        master.stop()


@pytest.mark.skipif(os.environ.get("UCAGENT_RUN_MASTER_DASHBOARD_BROWSER_TESTS") != "1",
                    reason="Requires opt-in Playwright browsers")
def test_launch_source_files_and_manifest_preview(tmp_path):
    """Follow the Adder guide through real HTTP previews without starting a worker."""
    playwright = pytest.importorskip("playwright.sync_api")
    expect = playwright.expect
    examples = Path(__file__).resolve().parents[1] / "examples" / "Adder"
    workspace, source = tmp_path / "master", tmp_path / "Adder"
    workspace.mkdir()
    source.mkdir()
    for name in ("Adder.v", "README.md"):
        (source / name).write_bytes((examples / name).read_bytes())
    settings = workspace / "config.yaml"
    settings.write_text("single: {agent: {backend: {key_name: opencode}}}\n")
    (source / "config.yaml").write_text("single: {agent: {backend: {key_name: codex}}}\n")
    cfg = Config({
        "applications": ["toffee-ut:ut"],
        "management": {
            "task_config": str(settings), "file_browser_roots": [],
            "profiles": {"standard": {}},
            "catalog": {"application_selectors": ["toffee-ut"], "allowed_workflows": ["toffee-ut:ut"]},
        },
        "deployment": {"launch_mode": ["process"], "default_env": []},
    })
    master = MasterApiServer(workspace=str(workspace), host="127.0.0.1", port=0, sock="", cfg=cfg)
    try:
        ok, message = master.start()
        assert ok, message
        with playwright.sync_playwright() as pw:
            browser = _browser(pw)
            try:
                page = browser.new_page()
                page.set_default_timeout(10000)
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(master.url().rstrip("/") + "/launch/")
                find = page.locator
                launch = find("#launch")
                find('.dir-row[data-dir="Adder"]').click()
                find('[data-yaml-path="Adder/launch.yaml"]').click()
                expect(find("#yaml-status")).to_contain_text("Applied Adder/launch.yaml")
                expect(launch).to_be_enabled(timeout=10000)
                expect(find("#dut-name")).to_have_value("Adder")
                expect(find("#task-name")).to_have_value("Adder")
                expect(find("#output")).to_have_value("ut_project")
                expect(find('[data-file-category="Adder.v"]')).to_have_value("main_verilog")
                expect(find('[data-file-category="README.md"]')).to_have_value("requirement")
                find("#preview-options summary").click()
                expect(find("#launch-preview")).to_contain_text("Adder")
                assert json.loads(find("#launch-effective").text_content())["output"] == "ut_project"

                find("#batch-mode").check()
                expect(find("#upload-files")).to_be_disabled()
                find('[data-file-path="Adder/launch.yaml"]').check()
                find("#add-batch-yaml").click()
                expect(find("#batch-queue")).to_contain_text("Adder/launch.yaml")
                expect(launch).to_have_text("Launch Batch")
                expect(launch).to_be_enabled()
                find("#clear-batch").click()
                expect(launch).to_be_disabled()
                find("#batch-mode").uncheck()
                find('[aria-label="Actions for launch.yaml"]').click()
                find('[data-yaml-path="Adder/launch.yaml"]').click()
                expect(find("#selected-toggle")).to_have_text("Selected (2)")

                find("#toggle-source-path").click()
                find("#new-source-path").fill(str(source))
                find("#new-source-path").press("Enter")
                expect(find('[data-file-path="Adder.v"]')).to_be_visible()
                find("#file-actions").click()
                responses = []
                def record_launch_response(response):
                    path = urlsplit(response.url).path
                    if path in ("/api/launch/backends", "/api/launch/preview"):
                        responses.append((path, response.status))

                page.on("response", record_launch_response)
                find("#select-directory").click()
                for term in (".v", ".md"):
                    find("#browse-search").fill(term)
                    find("#select-all-files").check()
                find("#browse-search").clear()
                expect(find("#selected-toggle")).to_have_text("Selected (2)")
                expect(find('[data-file-path="config.yaml"]')).not_to_be_checked()
                try:
                    expect(launch).to_be_enabled(timeout=10000)
                except AssertionError as error:
                    readiness = find("#launch-readiness").text_content(timeout=1000)
                    roles = find("[data-file-category]").evaluate_all("inputs => inputs.map(i => i.value)")
                    error.add_note(f"Launch readiness: {readiness!r}, roles: {roles}, responses: {responses}")
                    raise
                config = find("#config")
                backend = find("#backend option:checked")
                expect(config).to_have_value("config.yaml")
                expect(config).to_have_attribute("title", str(settings))
                expect(backend).to_have_text("opencode")

                # The same text has different ownership when selected from the DUT.
                find('[aria-label="Actions for config.yaml"]').click()
                find('[data-use-config="config.yaml"]').click()
                expect(find('[data-file-category="config.yaml"]')).to_have_value("config")
                expect(launch).to_be_enabled(timeout=10000)
                expect(config).to_have_value("config.yaml")
                expect(backend).to_have_text("codex")
                config.clear()
                config.fill("config.yaml")
                expect(launch).to_be_enabled(timeout=10000)
                expect(backend).to_have_text("codex")
                config.clear()
                config.blur()
                expect(launch).to_be_enabled(timeout=10000)
                expect(config).to_have_attribute("title", str(settings))
                expect(backend).to_have_text("opencode")
                find('[aria-label="Actions for config.yaml"]').click()
                find('[data-remove-file="config.yaml"]').click()
                expect(find("#selected-toggle")).to_have_text("Selected (2)")

                find("#upload-files-input").set_input_files([examples / "Adder.v", examples / "README.md"])
                expect(find("#yaml-status")).to_contain_text("Uploaded 2 file(s)")
                expect(launch).to_be_enabled(timeout=10000)
                expect(find("#dut-name")).to_have_value("Adder")
                assert not master._tasks and not errors
            finally:
                browser.close()
    finally:
        master.stop()

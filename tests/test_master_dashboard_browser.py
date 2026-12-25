"""Exercise the Master Dashboard's active and superseded tab lifetimes."""

import os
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

"""Exercise the Master Dashboard's active and superseded tab lifetimes."""

import os
from urllib.parse import urlsplit

import pytest

from runtime_requirements import launch_browser
from ucagent.interfaces.server.api_master import MasterApiServer
from ucagent.util.config import Config


@pytest.mark.skipif(os.environ.get("UCAGENT_RUN_MASTER_DASHBOARD_BROWSER_TESTS") != "1",
                    reason="Requires opt-in Playwright browsers")
def test_superseded_dashboard_stops_network_activity(tmp_path):
    """Cancel a pending refresh and suppress polling until the old tab is reactivated."""
    playwright_api = pytest.importorskip("playwright.sync_api")
    expect = playwright_api.expect
    master = MasterApiServer(
        workspace=str(tmp_path), host="127.0.0.1", port=0, sock="",
        cfg=Config({"launch": {"file_browser_roots": []}}).freeze(),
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
            browser = launch_browser(playwright, "webkit")
            context = browser.new_context()
            context.set_default_timeout(5000)
            try:
                old_tab = context.new_page()
                old_tab.clock.install()
                old_tab.goto(master.url())
                expect(old_tab.get_by_text("No tasks or clients found.")).to_be_visible()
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
                active_tab.clock.install()
                with (old_tab.expect_event("requestfailed", predicate=is_agent_list),
                      old_tab.expect_event("requestfailed", predicate=is_metadata)):
                    active_tab.goto(master.url())
                overlay = old_tab.get_by_role("dialog", name="Dashboard opened in another tab", exact=False)
                expect(overlay).to_be_visible()
                expect(old_tab.locator("header")).to_have_attribute("inert", "")
                expect(active_tab.get_by_text("No tasks or clients found.")).to_be_visible()

                old_requests = []
                old_tab.on("request", lambda request: old_requests.append(request.url))
                old_tab.clock.run_for(31_000)
                old_tab.evaluate("refreshNow()")
                assert old_requests == []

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

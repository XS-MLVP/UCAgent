"""Verify file preview navigation through live CMD and Master listeners."""

import os
from types import SimpleNamespace
import time
from urllib.parse import urlsplit

import httpx
import pytest

from runtime_requirements import launch_browser
from test_workspace_access import saved_workspace
from ucagent.interfaces.server.api_cmd import ControlApiServer
from ucagent.interfaces.server.api_master import MasterApiServer
from ucagent.runtime.control.controller import Controller
from ucagent.util.config import Config


@pytest.fixture
def preview_services(tmp_path, monkeypatch):
    """Expose a saved child workspace directly and through both Master proxy routes."""
    root = tmp_path / "cmd"
    root.mkdir()
    child = saved_workspace(root / "child space")
    docs = child / "docs"
    docs.mkdir()
    (docs / "guide's.md").write_text(
        "# Guide\n\n[Jump](#some-heading)\n\n## Some heading\n\n"
        "[Relative](../notes%20%23%3F.md?mode=doc#topic)\n\n"
        "[Workspace root](/api/report.py)\n\n"
        "[Binary](/archive%20%23%3F.bin)\n\n"
        "[Raw](/workspace/notes%20%23%3F.md)\n\n"
        "[External](https://example.com/readme)\n\n"
        "![Relative image](icon.svg) ![Root image](/docs/icon.svg)\n\n"
        "\x60\x60\x60yaml\nkey: value\n\x60\x60\x60\n\n"
        "<a id=\"verbatim-anchor\"></a>\n\n"
        "<script>window.untrusted = true</script>\n\n"
        '<img src="missing.svg" onerror="window.untrusted = true">\n\n'
        '<a href="javascript:window.untrusted=true">Unsafe</a>\n',
        encoding="utf-8",
    )
    (docs / "icon.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"><rect width="16" height="16"/></svg>',
        encoding="utf-8",
    )
    (docs / "report.html").write_text('<h1>Native report</h1><img src="icon.svg">', encoding="utf-8")
    (child / "notes #?.md").write_text("# Topic\n\nThis belongs to the selected child.", encoding="utf-8")
    (child / "archive #?.bin").write_bytes(b"\x00archive")
    (child / "api").mkdir()
    (child / "api/report.py").write_text("print('hello')\n", encoding="utf-8")

    cmd = ControlApiServer(Controller(SimpleNamespace(
        workspace=str(root), cfg=Config({"cmd_api": {"xpra": {}, "waveform_viewers": {}}}),
    )), port=0, sock="", password="child-preview")
    master = MasterApiServer(workspace=str(tmp_path / "master"), port=0, sock="", password="master-preview",
                             cfg=Config({"launch": {"file_browser_roots": []}}).freeze())
    try:
        assert cmd.start()[0]
        service = {"status": "running", "password": cmd.password, "tcp_url": cmd.url()}
        monkeypatch.setattr(master, "_get_task", lambda task_id: {"task_id": task_id, "cmd_api": service})
        monkeypatch.setattr(master, "_refresh_task_runtime_info_from_agent", lambda task: None)
        master._agents["child"] = {"id": "child", "last_seen": time.time(),
                                   "cmd_api_tcp": cmd.url(), "cmd_api_password": cmd.password}
        assert master.start()[0]
        master_url = master.url().replace("0.0.0.0", "127.0.0.1")
        yield {
            "direct": (cmd.url(), "", cmd.password),
            "task": (master_url, "/task/child/cmd", master.password),
            "agent": (master_url, "/agent/child/cmd", master.password),
        }
    finally:
        master.stop()
        cmd.stop()


@pytest.mark.parametrize("target", ["task", "agent"])
def test_master_file_preview_redirects_stay_on_the_child(preview_services, target):
    """Keep raw redirects, escaped filenames and child selection inside the CMD proxy."""
    base, prefix, password = preview_services[target]
    path = "/archive%20%23%3F.bin"
    query = "?sub_workspace=child%20space&flag=a%2Bb"
    with httpx.Client(base_url=base, auth=("user", password)) as client:
        response = client.get(prefix + "/view" + path + query)
        assert response.status_code == 307, response.text
        assert response.headers["location"] == prefix + "/workspace" + path + query
        assert client.get(response.headers["location"]).content == b"\x00archive"
        page = client.get(prefix + "/view/notes%20%23%3F.md" + query)
        assert page.status_code == 200, page.text
        assert prefix + "/static/share/file-preview.js" in page.text
        assert prefix + "/workspace/notes%20%23%3F.md" in page.text


@pytest.mark.skipif(os.environ.get("UCAGENT_RUN_FILE_PREVIEW_BROWSER_TESTS") != "1",
                    reason="Requires opt-in Playwright browsers")
@pytest.mark.parametrize("target", ["direct", "task", "agent"])
def test_file_preview_in_browser(preview_services, target):
    """Open standalone and modal previews and follow real Markdown links."""
    playwright_api = pytest.importorskip("playwright.sync_api")
    base, prefix, password = preview_services[target]
    service = base + prefix
    selection = "?sub_workspace=child%20space"
    with playwright_api.sync_playwright() as playwright:
        browser = launch_browser(playwright, "webkit")
        context = browser.new_context(http_credentials={"username": "user", "password": password})
        page = context.new_page()
        page.set_default_timeout(5000)
        try:
            page.goto(service + "/view/docs/guide%27s.md" + selection)
            article = page.locator(".file-markdown")
            assert article.get_by_role("heading", name="Guide").inner_text() == "Guide"
            assert article.locator("#some-heading").count() == 1
            assert article.locator("#verbatim-anchor").count() == 1
            assert article.locator("details summary").inner_text() == "YAML"
            assert article.get_by_text("Unsafe").get_attribute("href") is None
            assert page.evaluate("typeof window.untrusted") == "undefined"
            assert article.get_by_role("link", name="External").get_attribute("href") == "https://example.com/readme"
            assert article.get_by_role("link", name="Raw").get_attribute("href").startswith(prefix + "/workspace/")
            assert article.get_by_role("link", name="Binary").get_attribute("href").startswith(prefix + "/view/")
            page.wait_for_function("Array.from(document.querySelectorAll('.file-markdown img[alt]')).every(img => img.naturalWidth === 16)")

            article.get_by_role("link", name="Jump").click()
            assert urlsplit(page.url).fragment == "some-heading"
            with page.expect_popup() as popup:
                article.get_by_role("link", name="Relative").click()
            linked = popup.value
            assert "selected child" in linked.locator("article").inner_text()
            url = urlsplit(linked.url)
            assert url.path == prefix + "/view/notes%20%23%3F.md"
            assert "mode=doc" in url.query and "sub_workspace" in url.query.replace("sub_worspace", "sub_workspace")
            assert url.fragment == "topic"
            linked.close()
            with page.expect_popup() as popup:
                article.get_by_role("link", name="Workspace root").click()
            linked = popup.value
            assert "print('hello')" in linked.locator(".file-code").inner_text()
            assert linked.locator(".view-gutter").inner_text() == "1\n2"
            assert urlsplit(linked.url).path == prefix + "/view/api/report.py"
            linked.close()

            page.locator("#file-preview-raw").click()
            assert "# Guide" in page.locator("body").inner_text()
            assert urlsplit(page.url).path.startswith(prefix + "/workspace/")

            page.goto(service + "/view/docs/report.html" + selection)
            assert page.frame_locator(".file-frame").locator("h1").inner_text() == "Native report"
            assert page.frame_locator(".file-frame").locator("img").evaluate("img => img.naturalWidth") == 16

            page.goto(service + "/" + selection)
            page.locator("#fm-body").get_by_text("docs", exact=True).click()
            row = page.locator("#fm-body tr").filter(has_text="guide's.md")
            row.wait_for()
            assert row.get_by_role("link", name="Open in browser").get_attribute("href").startswith(prefix + "/view/")
            row.get_by_role("button", name="View").click()
            modal = page.locator("#view-modal")
            assert modal.locator("article h1").inner_text() == "Guide"
            assert modal.get_by_role("link", name="Workspace root").get_attribute("href").startswith(prefix + "/view/api/")
            modal.get_by_role("button", name="Show Raw").click()
            assert "# Guide" in modal.locator(".file-code").inner_text()
        finally:
            context.close()
            browser.close()

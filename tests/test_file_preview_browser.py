"""Verify file preview navigation through live CMD and Master listeners."""

import os
from types import SimpleNamespace
import time
from urllib.parse import parse_qs, urlsplit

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

    master_root = tmp_path / "master"
    for workspace in (child, master_root):
        results = workspace / "ut_project/results"
        (results / "run #1").mkdir(parents=True)
        (results / "<report> #?.md").write_text("# Directory report", encoding="utf-8")
        (results / "example.py").write_text("def example():\n    return 'directory report'\n", encoding="utf-8")
        (results / "archive #?.bin").write_bytes(b"\x00results")
        (results / "outside").symlink_to(tmp_path, target_is_directory=True)
        if hasattr(os, "mkfifo"):
            os.mkfifo(results / "live-pipe")
    (root / "ut_project/results").mkdir(parents=True)
    (root / "ut_project/results/wrong.txt").write_text("Outside the selected child", encoding="utf-8")

    cmd = ControlApiServer(Controller(SimpleNamespace(
        workspace=str(root), cfg=Config({'services': {'cmd': {'xpra': {}, 'waveform_viewers': {}}}}),
    )), port=0, sock="", password="child-preview")
    master = MasterApiServer(workspace=str(master_root), port=0, sock="", password="master-preview",
                             cfg=Config({'management': {'file_browser_roots': []}}).freeze())
    (master_root / "private-alias").symlink_to(master_root / ".ucagent/master_db", target_is_directory=True)
    try:
        assert cmd.start()[0]
        service = {"status": "running", "password": cmd.password, "tcp_url": cmd.url()}
        task = {"task_id": "child", "client_id": "run-A", "cmd_api": service}
        cmd._console_capture.events.identity.update(client_id=task["client_id"], agent_role="super")
        cmd.agent.multi_agent = SimpleNamespace(sub_workspace=lambda actor, attempt: (child, True))
        monkeypatch.setattr(master, "_get_task", lambda task_id: task)
        monkeypatch.setattr(master, "_refresh_task_runtime_info_from_agent", lambda task: None)
        master._agents["child"] = {"id": "child", "last_seen": time.time(),
                                   "cmd_api_tcp": cmd.url(), "cmd_api_password": cmd.password}
        assert master.start()[0]
        master_url = master.url().replace("0.0.0.0", "127.0.0.1")
        yield {
            "master": (master_url, "", master.password),
            "current": task,
            "execution": (master_url, "/task/child/execution/run-A/cmd", master.password),
            "sub": (master_url, "/task/child/execution/run-A/cmd/api/local-actors/run-A/worker/1", master.password),
            "direct-sub": (cmd.url(), "/api/local-actors/run-A/worker/1", cmd.password),
            "direct": (cmd.url(), "", cmd.password),
            "task": (master_url, "/task/child/cmd", master.password),
            "agent": (master_url, "/agent/child/cmd", master.password),
        }
    finally:
        master.stop()
        cmd.stop()


@pytest.mark.parametrize("target", ["master", "direct", "task", "agent"])
def test_workspace_directory_view(preview_services, target):
    """Follow directory and file links under the same service and workspace."""
    base, prefix, password = preview_services[target]
    view = prefix + "/view"
    selection = "" if target == "master" else "sub_workspace=child%20space&"
    query = "?" + selection + "flag=a%2Bb&mode=results"
    escaped_query = query.replace("&", "&amp;")
    directory = view + "/ut_project/results"
    child = directory + "/run%20%231"
    report = directory + "/%3Creport%3E%20%23%3F.md"
    binary = directory + "/archive%20%23%3F.bin"

    with httpx.Client(base_url=base) as client:
        assert client.get(directory + query).status_code == 401
        assert client.get(report + query).status_code == 401
        assert client.get(prefix + "/workspace/ut_project/results/archive%20%23%3F.bin" + query).status_code == 401
        assert client.get(prefix + "/api/file", params={"path": "ut_project/results/<report> #?.md"}).status_code == 401
        client.auth = ("user", password)

        listing = client.get(directory + query)
        assert listing.status_code == 200, listing.text
        assert listing.headers["content-type"].startswith("text/html")
        assert listing.headers["cache-control"] == "no-cache"
        assert prefix + "/static/share/file-preview.css?v=" in listing.text
        assert prefix + "/static/share/ucagent-shell.js?v=" in listing.text
        assert f'href="{child}{escaped_query}">run #1/</a>' in listing.text
        assert f'href="{report}{escaped_query}">&lt;report&gt; #?.md</a>' in listing.text
        assert f'href="{binary}{escaped_query}"' in listing.text
        assert f'href="{view}/ut_project{escaped_query}">Parent directory</a>' in listing.text
        assert "wrong.txt" not in listing.text
        assert "outside" not in listing.text
        assert "live-pipe" not in listing.text

        assert client.get(directory + "/" + query).text == listing.text
        head = client.head(directory + query)
        assert head.status_code == 200 and head.content == b""
        for root in (view, view + "/"):
            root_listing = client.get(root + query)
            assert root_listing.status_code == 200, root_listing.text
            assert "Parent directory" not in root_listing.text
        assert "This directory is empty." in client.get(child + query).text
        assert 'data-kind="markdown"' in client.get(report + query).text
        raw = client.get(binary + query, follow_redirects=True)
        assert raw.content == b"\x00results"
        if target == "master":
            assert raw.headers["content-security-policy"] == "sandbox allow-scripts"
        assert client.get(directory + "/outside" + query).status_code == 403
        assert client.get(directory + "/missing" + query).status_code == 404
        assert client.post(directory + query).status_code == 405


def test_master_directory_view_excludes_private_server_state(preview_services):
    """Do not expose the Master database or connection credentials through workspace views."""
    base, _, password = preview_services["master"]
    with httpx.Client(base_url=base, auth=("user", password)) as client:
        assert "master_db" not in client.get("/view/.ucagent").text
        assert "private-alias" not in client.get("/view/").text
        for directory in (".ucagent/master_db", "private-alias"):
            assert client.get("/view/" + directory).status_code == 403
            path = directory + "/connection.json"
            assert client.get("/workspace/" + path).status_code == 403
            assert client.get("/api/file", params={"path": path}).status_code == 403


@pytest.mark.skipif(os.environ.get("UCAGENT_RUN_FILE_PREVIEW_BROWSER_TESTS") != "1",
                    reason="Requires opt-in Playwright browsers")
@pytest.mark.parametrize("target", ["master", "task", "execution", "direct-sub", "sub"])
def test_directory_navigation_in_browser(preview_services, target):
    """Navigate into a child directory, back to its parent and into a Markdown preview."""
    playwright_api = pytest.importorskip("playwright.sync_api")
    base, prefix, password = preview_services[target]
    selection = "?flag=a%2Bb&flag=two"
    if target not in {"master", "direct-sub", "sub"}:
        selection += "&sub_workspace=child%20space"
    with playwright_api.sync_playwright() as playwright:
        browser = launch_browser(playwright, "webkit")
        try:
            page = browser.new_page(http_credentials={"username": "user", "password": password})
            page.goto(base + prefix + "/view/ut_project/results" + selection)
            child = page.get_by_role("link", name="run #1/")
            destination = urlsplit(child.get_attribute("href"))
            assert destination.path == prefix + "/view/ut_project/results/run%20%231"
            assert parse_qs(destination.query) == parse_qs(selection[1:])
            child.click()
            playwright_api.expect(page.get_by_text("This directory is empty.")).to_be_visible()
            page.get_by_role("link", name="Parent directory").click()
            page.get_by_role("link", name="<report> #?.md").click()
            playwright_api.expect(page.get_by_role("heading", name="Directory report")).to_be_visible()
        finally:
            browser.close()


@pytest.mark.skipif(os.environ.get("UCAGENT_RUN_FILE_PREVIEW_BROWSER_TESTS") != "1",
                    reason="Requires opt-in Playwright browsers")
@pytest.mark.parametrize("target", ["master", "direct", "task", "agent"])
def test_workspace_views_share_theme_controls_in_browser(preview_services, target):
    """Change the theme on a standalone view and synchronize it across open tabs."""
    playwright_api = pytest.importorskip("playwright.sync_api")
    expect = playwright_api.expect
    base, prefix, password = preview_services[target]
    directory = base + prefix + "/view/ut_project/results"
    selection = "" if target == "master" else "?sub_workspace=child%20space"
    with playwright_api.sync_playwright() as playwright:
        browser = launch_browser(playwright, "webkit")
        context = browser.new_context(http_credentials={"username": "user", "password": password})
        try:
            preview = context.new_page()
            preview.route("**/static/share/ucagent-shell.js", lambda route: route.fulfill(
                content_type="text/javascript", body="window.UCAgentShell = {initTheme() {}};"
            ))
            preview.goto(directory + "/example.py" + selection)
            preview_themes = preview.get_by_role("group", name="Theme switcher")
            expect(preview_themes.get_by_role("button", name="Dark", pressed=True)).to_be_visible()
            preview_themes.get_by_role("button", name="Light").click()
            expect(preview.locator("#file-preview .file-code")).to_have_css("background-color", "rgb(244, 247, 251)")
            expect(preview.locator(".hljs-keyword").first).to_have_css("color", "rgb(124, 58, 237)")

            listing = context.new_page()
            listing.goto(directory + selection)
            listing_themes = listing.get_by_role("group", name="Theme switcher")
            expect(listing_themes.get_by_role("button", name="Light", pressed=True)).to_be_visible()
            expect(listing.locator("html")).to_have_css("color-scheme", "light")

            dashboard = context.new_page()
            dashboard.goto(base + "/")
            dashboard_themes = dashboard.get_by_role("group", name="Theme switcher")
            expect(dashboard_themes.get_by_role("button", name="Light", pressed=True)).to_be_visible()

            listing_themes.get_by_role("button", name="Graphite").click()
            expect(dashboard_themes.get_by_role("button", name="Graphite", pressed=True)).to_be_visible()
            expect(preview_themes.get_by_role("button", name="Graphite", pressed=True)).to_be_visible()
            expect(preview.locator("html")).to_have_css("color-scheme", "dark")
            expect(preview.locator("body")).to_have_css("background-color", "rgb(21, 26, 32)")

            dashboard_themes.get_by_role("button", name="Dark").click()
            expect(preview_themes.get_by_role("button", name="Dark", pressed=True)).to_be_visible()
            preview.reload()
            expect(preview_themes.get_by_role("button", name="Dark", pressed=True)).to_be_visible()
        finally:
            context.close()
            browser.close()


@pytest.mark.parametrize("target", ["task", "agent", "execution", "direct-sub", "sub"])
def test_master_file_preview_redirects_stay_on_the_child(preview_services, target):
    """Keep raw redirects, escaped filenames and child selection inside the CMD proxy."""
    base, prefix, password = preview_services[target]
    path = "/archive%20%23%3F.bin"
    query = "?flag=a%2Bb&flag=two" if target in {"direct-sub", "sub"} else "?sub_workspace=child%20space&flag=a%2Bb"
    with httpx.Client(base_url=base, auth=("user", password)) as client:
        response = client.get(prefix + "/view" + path + query)
        assert response.status_code == 307, response.text
        location = urlsplit(response.headers["location"])
        assert location.path == prefix + "/workspace" + path
        assert parse_qs(location.query) == parse_qs(query[1:])
        assert client.get(response.headers["location"]).content == b"\x00archive"
        page = client.get(prefix + "/view/notes%20%23%3F.md" + query)
        assert page.status_code == 200, page.text
        assert prefix + "/static/share/file-preview.js" in page.text
        assert prefix + "/workspace/notes%20%23%3F.md" in page.text
        if target == "direct-sub":
            assert client.get(response.headers["location"].replace("run-A", "run-B")).status_code == 409
        if target in {"execution", "sub"}:
            preview_services["current"]["client_id"] = "run-B"
            assert client.get(response.headers["location"]).status_code == 409


@pytest.mark.skipif(os.environ.get("UCAGENT_RUN_FILE_PREVIEW_BROWSER_TESTS") != "1",
                    reason="Requires opt-in Playwright browsers")
@pytest.mark.parametrize("target", ["direct", "task", "agent", "execution", "direct-sub", "sub"])
def test_file_preview_in_browser(preview_services, target):
    """Open standalone and modal previews and follow real Markdown links."""
    playwright_api = pytest.importorskip("playwright.sync_api")
    base, prefix, password = preview_services[target]
    service = base + prefix
    selection = "" if target in {"direct-sub", "sub"} else "?sub_workspace=child%20space"
    params = parse_qs(selection[1:])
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
            assert parse_qs(url.query) == {"mode": ["doc"], **params}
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
            assert parse_qs(urlsplit(page.url).query) == params

            page.goto(service + "/view/docs/report.html" + selection)
            assert page.frame_locator(".file-frame").locator("h1").inner_text() == "Native report"
            assert page.frame_locator(".file-frame").locator("img").evaluate("img => img.naturalWidth") == 16

            page.goto(service + "/" + selection)
            wave = urlsplit(page.evaluate('_waveUrlForMeta("sample")'))
            assert wave.path == prefix + "/wave/"
            assert parse_qs(wave.query) == {"meta": ["sample"], **params}
            page.locator("#fm-body").get_by_text("docs", exact=True).click()
            row = page.locator("#fm-body tr").filter(has_text="guide's.md")
            row.wait_for()
            opened = urlsplit(row.get_by_role("link", name="Open in browser").get_attribute("href"))
            assert opened.path.startswith(prefix + "/view/")
            assert parse_qs(opened.query) == params
            row.get_by_role("button", name="View").click()
            modal = page.locator("#view-modal")
            assert modal.locator("article h1").inner_text() == "Guide"
            assert modal.get_by_role("link", name="Workspace root").get_attribute("href").startswith(prefix + "/view/api/")
            modal.get_by_role("button", name="Show Raw").click()
            assert "# Guide" in modal.locator(".file-code").inner_text()
        finally:
            context.close()
            browser.close()


@pytest.mark.skipif(os.environ.get("UCAGENT_RUN_FILE_PREVIEW_BROWSER_TESTS") != "1",
                    reason="Requires opt-in Playwright browsers")
def test_agent_workspace_round_trip_discards_pending_panels(preview_services):
    """Exercise the real page through A → B → A with delayed success and failure responses."""
    playwright_api = pytest.importorskip("playwright.sync_api")
    base, _, password = preview_services["direct"]
    with playwright_api.sync_playwright() as playwright:
        browser = launch_browser(playwright, "chromium", executable_path=os.getenv("CHROMIUM_EXECUTABLE"))
        try:
            page = browser.new_page(http_credentials={"username": "user", "password": password})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("dialog", lambda dialog: (errors.append(dialog.message), dialog.dismiss()))
            page.goto(base + "/?sub_workspace=child%20space")
            page.locator("#fm-body").get_by_text("docs", exact=True).wait_for()
            page.evaluate("""async () => {
              const pending = [];
              const panels = [fetchStatus, fetchMission, fetchTools, fetchChangedFiles,
                              fetchRuntimeStatus, () => fetchFiles("docs")];
              const original = apiFetch;
              apiFetch = path => new Promise((resolve, reject) => pending.push({path, resolve, reject}));
              const old = panels.map(fn => fn());
              await Promise.resolve();
              if (pending.length !== panels.length) throw Error("Missing delayed request");
              apiFetch = original;
              exitSubWorkspace();
              changeWorkspace("child space");
              await fetchFiles("");
              for (const {path, resolve, reject} of pending) {
                if (path.startsWith("/api/files")) reject(Error("stale file request"));
                else if (path.startsWith("/api/mission")) resolve({data:{mission_name:"obsolete",stages:[]}});
                else if (path.startsWith("/api/status")) resolve({data:{obsolete:true}});
                else if (path.startsWith("/api/runtime")) reject(Error("obsolete badge"));
                else resolve({data:[{name:"obsolete",file:"obsolete.txt",call_count:1}]});
              }
              await Promise.all(old);
            }""")
            assert "obsolete" not in page.locator("body").inner_text()
            assert page.locator("#workspace-mode-label").inner_text() == "Sub Workspace: child space"
            assert page.locator("#fm-body").get_by_text("docs", exact=True).is_visible()
            assert not errors
        finally:
            browser.close()


@pytest.mark.skipif(os.environ.get("UCAGENT_RUN_FILE_PREVIEW_BROWSER_TESTS") != "1",
                    reason="Requires opt-in Playwright browsers")
def test_saved_workspace_opens_launch_before_registration(tmp_path, monkeypatch):
    """Review a local Single from Saved Workspaces without creating a record until confirmation."""
    from ucagent.util.workspace_identity import task_directory, write_workspace_identity

    playwright_api = pytest.importorskip("playwright.sync_api")
    expect = playwright_api.expect
    root = tmp_path / "master"
    child = saved_workspace(task_directory(root, "task-11", "DUT", "toffee-ut:ut", "named"))
    write_workspace_identity(child, "single", "DUT", task_id="task-11", workflow="toffee-ut:ut",
                             task_name="named", prepared=True)
    viewer = tmp_path / "viewer"
    viewer.mkdir()
    cmd = ControlApiServer(Controller(SimpleNamespace(
        workspace=str(viewer), cfg=Config({'services': {'cmd': {'xpra': {}, 'waveform_viewers': {}}}}),
    )), port=0, sock="", password="local-viewer")
    cmd.controller.workspace_access.task_root = root
    master = MasterApiServer(workspace=str(root), host="127.0.0.1", port=0, sock="", password="operator",
                             cfg=Config({'management': {'file_browser_roots': []}}).freeze())
    # Exercise actual admission while keeping the selected workspace in the queue.
    monkeypatch.setattr(master.management, "capacity", lambda *args, **kwargs: False)
    try:
        assert cmd.start()[0]
        master._agents["self"] = {"id": "self", "last_seen": time.time(),
                                  "cmd_api_tcp": cmd.url(), "cmd_api_password": cmd.password}
        assert master.start()[0]
        with playwright_api.sync_playwright() as playwright:
            browser = launch_browser(playwright, "webkit")
            try:
                context = browser.new_context(http_credentials={"username": "user", "password": master.password})
                context.set_default_timeout(5000)
                writes = []
                context.on("request", lambda r: writes.append(r) if r.method == "POST" and urlsplit(r.url).path in {
                    "/api/launch/start", "/api/relaunch", "/api/tasks"} else None)
                listing = context.new_page()
                listing.goto(master.url() + "/agent/self/cmd/complete/")
                with context.expect_page() as opened:
                    listing.locator("#workspace-body").get_by_role("link", name="Open").click()
                page = opened.value
                page.locator("#workspace-relaunch-btn").click()
                expect(page.locator("#existing-submit")).to_be_enabled()
                assert urlsplit(page.url).path == "/launch/"
                assert parse_qs(urlsplit(page.url).query) == {
                    "action": ["resume"], "task_id": ["task-11"], "sub_workspace": [child.name]}
                page.reload()
                expect(page.locator("#existing-submit")).to_be_enabled()
                expect(page.locator("#existing-summary dd")).to_have_text([
                    "task-11", "No recorded execution", str(child), "DUT", "toffee-ut:ut", "Single", "Prepared", "Stage 0"])
                assert not writes and not master._workspaces and not master._tasks
                page.locator("#existing-submit").click()
                expect(page.locator("#existing-result")).to_contain_text("waiting")
                assert len(writes) == 1
                body = writes[0].post_data_json
                assert body == {"sub_workspace": child.name, "submission_key": body["submission_key"]}
                task = master._tasks["task-11"]
                assert task["workspace_dir"] == str(child) and task["submission_key"] == body["submission_key"]
                expect(page.locator("#existing-result")).to_contain_text(task["client_id"])
            finally:
                browser.close()
    finally:
        master.stop()
        cmd.stop()

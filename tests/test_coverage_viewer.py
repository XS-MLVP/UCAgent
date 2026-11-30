"""UnitTest coverage reports use the generic Xpra sessions API."""

import html
import json
import re
import shlex
import shutil
import subprocess
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from ucagent.interfaces.server.api_cmd import ControlApiServer
from ucagent.runtime.control.controller import Controller
from ucagent.util.config import Config
from test_waveform_routes import Sessions


def application(root, simulator="vcs"):
    """Generate the native-viewer portion of the current UnitTest report."""
    from unit_test.pytest_report import render_native_coverage_viewers

    database = root / ("DUT data.vdb" if simulator == "vcs" else "DUT data.cdb")
    database.mkdir(parents=True)
    report = render_native_coverage_viewers([{"path": str(database), "database": str(database)}])
    viewer, command = (html.unescape(value) for value in re.search(r'data-viewer="([^"]+)" data-command="([^"]+)"', report).groups())
    page = root / "index.html"
    page.write_text(report, encoding="utf-8")
    payload = {"name": viewer, "command": command, "mode": "gui", "cwd": "."}
    return page, payload


@pytest.mark.parametrize("simulator", ["vcs", "uvs"])
def test_provider_page_uses_generic_authenticated_xpra_api(tmp_path, simulator):
    """Coverage needs no special request schema, routes, config or resolver."""
    server = ControlApiServer(Controller(SimpleNamespace(
        workspace=str(tmp_path), cfg=Config({"cmd_api": {"xpra": {}}}))),
        sock="", password="coverage-password")
    server._xpra = Sessions()
    client = TestClient(server._app)
    client.auth = ("user", server.password)
    try:
        page, payload = application(tmp_path / "nested", simulator)
        assert set(payload) == {"command", "mode", "name", "cwd"}
        assert not server._xpra.created
        response = client.get("/workspace/" + page.relative_to(tmp_path).as_posix())
        assert response.status_code == 200
        assert not server._xpra.created
        assert client.post("/api/xpra/sessions", json=payload, auth=("bad", "bad")).status_code == 401
        response = client.post("/api/xpra/sessions", json=payload)
        assert response.status_code == 201, response.text
        expected = (["verdi", "-cov", "-covdir", str(tmp_path / "nested/DUT data.vdb")]
                    if simulator == "vcs" else ["uvd", "-ucdb", str(tmp_path / "nested/DUT data.cdb")])
        assert shlex.split(server._xpra.created[0]["command"]) == expected
    finally:
        server._running = True
        server.stop()


@pytest.mark.parametrize('prefix', ['', '/task/abc/cmd', '/agent/xyz/cmd'])
def test_browser_bridge_preserves_proxy_prefix(tmp_path, prefix):
    """Execute the launch-page JavaScript through POST and viewer navigation."""
    if not shutil.which('node'):
        pytest.skip('Node.js is required for the browser bridge contract')
    page, payload = application(tmp_path)
    script = re.search(r'<script>(.*?)</script>', page.read_text(), re.S)[1]
    current = 'http://localhost:8765' + prefix + '/workspace/report/' + page.name + '?sub_workspace=child'
    harness = '''
const vm = require('vm');
const assert = require('assert');
const requests = [], navigations = [];
(async () => {
  let click;
  const node = {querySelector: () => ({textContent:''}), addEventListener: (_, cb) => {click = cb;}};
  const location = {href:CURRENT, replace: value => navigations.push(String(value))};
  vm.runInNewContext(SCRIPT, {URL, location, document:{getElementById: () => node},
    fetch: async (url, options) => {requests.push([String(url), options]);
      return {ok:true, json:async()=>({viewer_path:'sessions/abc/view'})};}});
  assert.equal(requests.length, 0);
  const button = {dataset:{viewer:PAYLOAD.name, command:PAYLOAD.command}};
  await click({target:{closest: () => button}});
  assert.equal(requests.length, 1);
  assert.equal(requests[0][0], BASE + 'sessions?sub_workspace=child');
  assert.equal(requests[0][1].method, 'POST');
  assert.deepEqual(JSON.parse(requests[0][1].body), PAYLOAD);
  assert.equal(navigations[0], BASE + 'sessions/abc/view');
})().catch(error => {console.error(error); process.exitCode = 1;});
'''
    declarations = '\n'.join('const ' + key + ' = ' + json.dumps(value) + ';' for key, value in {
        'CURRENT': current, 'SCRIPT': script, 'BASE': 'http://localhost:8765' + prefix + '/api/xpra/',
        'PAYLOAD': payload,
    }.items())
    completed = subprocess.run(['node', '-e', declarations + harness], text=True, capture_output=True)
    assert completed.returncode == 0, completed.stderr
def test_test_tool_loads_unit_test_report_plugin(tmp_path):
    """Use the UnitTest report plugin and a workspace-local destination."""
    from unit_test.testops import RunUnityChipTest
    tool = RunUnityChipTest(workspace=str(tmp_path))
    args = tool.get_pytest_args()
    assert "unit_test.pytest_report" in args
    assert f"--ucagent-report-dir={tmp_path / 'uc_test_report'}" in args
    assert not any(arg.startswith(("--coverage-application-", "--custom-key-value=")) for arg in args)


def test_test_tool_serializes_list_options(tmp_path):
    """List-valued pytest options become repeated flags, not Python list strings."""
    from unit_test.testops import RunUnityChipTest
    tool = RunUnityChipTest(workspace=str(tmp_path))
    tool.set_pytest_args({'deselect': ['test_api.py::test_a', 'test_api.py::test_b']})
    args = tool.get_pytest_args()
    assert [arg for arg in args if arg.startswith('--deselect=')] == [
        '--deselect=test_api.py::test_a', '--deselect=test_api.py::test_b']


# Xpra GUI Applications and Interactive Console

The CMD WebUI can display server-side graphical applications in the browser via Xpra, or run interactive commands through a graphical terminal. The **Xpra** button on the Agent Dashboard opens the session management page; clicking **Create session** opens the creation dialog; the **Open** link for each session directly opens the application display page. The display page uses the UCAgent interface, reusing the protocol and rendering libraries of the official HTML5 client, and no longer displays the official connection form.

Sessions belong to the CMD service that created them. They do not discover, take over, or delete Xpra sessions started by other users or services on the same machine. Xpra connects independently and can run alongside either terminal mode started by the same Agent.

## Installation and Startup Requirements

Install the Xpra server, X11 support, a virtual display program such as Xvfb, and the official [xpra-html5](https://github.com/Xpra-org/xpra-html5) client assets where the CMD service runs. Console mode also requires a graphical terminal, which defaults to `xterm`. The server must support `seamless` mode and HTML5 over a private Unix socket. Integration tests use the locally installed version.

The CMD service and applications can run on Linux hosts or Docker containers with these dependencies. Users open the session manager and display page in a browser. Browser regression tests support Chromium and WebKit and can also use an installed Chrome to test direct and Master-proxied access.

The CMD service can still start if Xpra is missing, and other APIs remain available. The management page will display prompts indicating missing programs or resources. The `status` endpoint checks executables, versions, and explicitly configured resource paths; when actually creating a session, it further checks whether the server and HTML5 service can start.

Xpra uses CMD authentication. From Master, open **Xpra** on the task page. To choose a direct address and password for a managed task, include this option at launch.

```text
--cmd-api --cmd-listen 127.0.0.1:8765 --cmd-password-file ./cmd.password
```

Direct access to `http://127.0.0.1:8765/api/xpra/` uses the same HTTP Basic authentication as the other CMD APIs (when no password is set on the CMD service, Xpra also allows passwordless access). HTML5 pages, static assets, and WebSockets follow the same policy, and passwords never appear in connection URLs. After signing in to CMD or Master on the management page, clicking **Open** verifies access from the session ID in the URL and connects automatically without re-entering an Xpra host, port, username, or password—though an unauthenticated browser must still sign in at the entry point first.

Because some browsers omit Basic auth headers during WebSocket handshakes, the display page fetches a 5-minute connection Cookie via an authenticated HTTP request before connecting. The Cookie is scoped with `HttpOnly`, `SameSite=Strict` (plus `Secure` over HTTPS) to the current session and proxy path: it cannot access management endpoints or other sessions, does not drop an active connection when it expires, and is automatically re-issued on reconnect. Command-line WebSocket clients can still authenticate directly with Basic auth.

## Configuration

Place the following settings in the UCAgent configuration file. The CMD service uses the resolved configuration; restart the UCAgent process running CMD after editing the file:

```yaml
services:
  cmd:
    xpra:
      executable: xpra
      max_sessions: 5
      terminal_command: [xterm, -e]
      html_dir: null
      startup_timeout: 20
      shutdown_timeout: 5
      presets:
        - label: Terminal
          name: Terminal
          mode: console
          command: bash -l
          cwd: .
          env: {}
          idle_timeout: -1
        - label: Browser
          name: Browser
          mode: gui
          command: chromium --no-first-run --no-default-browser-check about:blank
          cwd: .
          env: {}
          idle_timeout: -1
        - label: Codex
          name: Codex
          mode: console
          command: codex
          cwd: .
          env: {}
          idle_timeout: -1
        - label: OpenCode
          name: OpenCode
          mode: console
          command: opencode
          cwd: .
          env: {}
          idle_timeout: -1
        - label: Qwen Code
          name: Qwen Code
          mode: console
          command: qwen
          cwd: .
          env: {}
          idle_timeout: -1
```

| Field | Purpose |
| --- | --- |
| `executable` | Xpra program name or executable file path |
| `max_sessions` | Number of simultaneously active sessions, default 5; must be a positive integer |
| `terminal_command` | List of startup arguments for the Console graphical terminal, followed by the appended application command and its arguments |
| `html_dir` | Official HTML5 asset directory; must contain `index.html`. With `null`, Xpra looks for the installed assets |
| `startup_timeout` | Seconds to wait for the HTML5 service to be ready, must be a positive number |
| `shutdown_timeout` | Seconds to wait for the associated Xpra to stop normally, forcibly reclaims after timeout |
| `presets` | List of shortcut buttons for the creation form; `[]` hides all buttons. A custom list completely replaces the default list |

Xpra uses a private temporary directory and Unix socket, and does not open an additional Xpra TCP port. Sessions isolate Xpra's system/user configuration directories to prevent listening settings or additional startup commands within them from bypassing CMD management; adjust this feature via the above UCAgent configuration.

## Creation Shortcut Buttons and Code Agent

Clicking **Create session** opens a dialog with five default shortcut buttons: **Terminal**, **Browser**, **Codex**, **OpenCode**, and **Qwen Code**. Clicking a button fills in the name, mode, command, working directory, environment variables, and idle timeout without launching a session or using quota; the program starts only after you review or adjust the fields and click **Create session**:

- **Terminal**: Starts `bash -l` in Console mode inside the configured graphical terminal (change the command to another installed shell such as `zsh -l` if needed).
- **Browser**: Starts `chromium --no-first-run --no-default-browser-check about:blank` in GUI mode (or point it to another installed browser such as Firefox). Because the browser runs inside the CMD service environment, its binary, network, and files all come from that environment.

Each `presets` entry requires `label` (button text) and `command`; remaining fields match the creation API (`name` defaults to an empty string, `mode` to `gui`, `cwd` to `.`, `env` to `{}`, and `idle_timeout` to `-1`). Code Agent presets should set `mode: console` explicitly so their interactive UI runs in the graphical terminal. You can change `command` to an absolute executable path or append supported CLI flags, while keeping `cwd` inside the workspace.

`codex`, `opencode`, and `qwen` must be installed and available on `PATH` in the **environment where the CMD service runs** (if CMD runs inside a container, host-side CLI installations are not visible inside it). Presets launch the interactive CLI directly, so initial login, model setup, and authorization still happen inside that CLI. Missing binaries trigger an install or path-fix prompt from the creation API and UI.

Because preset fields are sent to the browser for display and editing, never place API keys, tokens, or passwords in preset commands or `env`—set credentials in the CMD runtime environment so child processes inherit them. Shortcut buttons leave each Code Agent's own login configuration and approval settings untouched.

The preset list can still be read even if Xpra or the target CLI is missing. If the format is invalid, the page displays a configuration error, and the manual creation form remains available.

## API

All interfaces uniformly use the `/api/xpra/` prefix.

| Method | Path | Description |
| --- | --- | --- |
| GET | `/api/xpra/` | Session management page |
| GET | `/api/xpra/status` | Program availability, version, Console terminal availability, and diagnostics |
| GET | `/api/xpra/presets` | Returns `{"presets": [...]}`, for the creation page to fill parameters; follows CMD/Master authentication |
| GET | `/api/xpra/sessions` | List of owned sessions, active count, maximum count |
| POST | `/api/xpra/sessions` | Create session; returns 201 after the HTML5 service is ready |
| GET | `/api/xpra/sessions/{id}` | Single session details, recent errors, and length-limited logs |
| DELETE | `/api/xpra/sessions/{id}` | Stop and delete the owned session |
| POST | `/api/xpra/sessions/{id}/connect` | Check the session and issue or refresh the connection Cookie for the current browser, returns 204 on success; still requires CMD/Master HTTP authentication |
| GET | `/api/xpra/sessions/{id}/view` | HTML5 display page with automatic connection |
| GET / HEAD | `/api/xpra/sessions/{id}/client/{path}` | UCAgent application display interface and official protocol, rendering resources |
| WebSocket | `/api/xpra/sessions/{id}/client/` | Screen, keyboard/mouse, and client protocol interaction |

Create a GUI session:

```bash
curl -u :your-password \
  -H 'Content-Type: application/json' \
  -d '{"name":"Clock","mode":"gui","command":"xclock","cwd":".","env":{}}' \
  http://127.0.0.1:8765/api/xpra/sessions
```

Creating a Console session uses the same interface and fields, for example:

```json
{
  "name": "Interactive shell",
  "mode": "console",
  "command": "bash -l",
  "cwd": ".",
  "env": {"TERM": "xterm-256color"},
  "idle_timeout": 300
}
```

GUI and Console sessions require `command`. The default `mode` is `gui`. If `name` is empty, it uses the executable name (the configured graphical terminal in Console mode). `cwd` defaults to the workspace root and `env` to an empty object. The working directory must exist inside the workspace, including after resolving symlinks.

The waveform viewer uses the same creation endpoint with `wave_meta` alone. The server uses the waveform metadata to launch the viewer without a `command` field.

Commands are split into arguments by quotes and do not automatically interpret shell expressions. When pipes, redirections, or shell initialization are needed, explicitly submit `bash -lc 'your command'`. Console mode appends the split arguments after `terminal_command`; GUI mode directly starts the application.

Sessions include `id`, `name`, `mode`, `command`, `cwd`, `idle_timeout`, `status`, `created_at`, `viewer_path`, and `last_error`; details also include `log_tail` with up to 200 lines of output. `viewer_path` is resolved relative to the current `/api/xpra/` base address. `created_at` is a Unix timestamp. Environment variable values are not returned as session fields; known credentials and submitted environment variable values are masked in captured logs.

## Coverage reports and Xpra

Open `vendor-coverage.html` from `RunToffee` in the UCAgent workspace browser, then follow its native viewer link to `native-viewers.html`. The Verdi and UVS buttons start `verdi` and `uvd` via Xpra using the database paths recorded when the report was generated. The CMD service needs the corresponding executable and access to those absolute paths. Verilator line coverage is visible directly in `coverage.html`.

## Display Page Operations

Clicking **Open** connects straight to the running application. Console sessions fill the available display area by default, while GUI sessions keep their own window dimensions and resize behavior. The top bar shows the live connection state and provides **Reconnect**, **Full screen**, **Sessions**, **Exit**, and a window switcher (including minimized windows).

- **Copy and paste (Console)**: Drag to select text, then right-click **Copy selection** to copy to your local clipboard (opening the menu preserves the selection, and Copy is disabled when nothing is selected) or **Paste** to paste into the terminal. `⌘C` / `⌘V` and `Ctrl+Shift+C` / `Ctrl+Shift+V` also work, leaving standard `Ctrl+C` for terminal interrupts. Grant clipboard permission if prompted; over plain HTTP or when blocked by browser policy, a manual copy/paste dialog opens instead. You can also choose **Paste text…**, paste into the local text box, and click **Paste into terminal** (nothing is sent until submission, and text is transmitted verbatim—so embedded newlines may execute commands).
- **Right-click behavior**: In Console mode, holding a modifier key (`Shift`, `Control`, `Command`, or `Alt`) while right-clicking forwards the click to the remote application. In GUI mode, right-clicks inside the application canvas always go to the remote application with no browser context menu, while the top bar keeps normal browser right-click behavior.
- **Exit, refresh, and reconnect**: Clicking **Exit** and confirming stops the application, deletes the session, disconnects the client, and returns to the session manager (auto-reconnect pauses during exit; errors let you retry). Closing a browser tab keeps the application running according to its `idle_timeout`. Refreshing re-authenticates and reconnects automatically; temporary drops retry up to 5 times with progress feedback, or you can click **Reconnect** manually. Deleted, exited, or unauthorized sessions display the exact reason and next step without redirecting to the upstream connection form. Initial connect never reads the clipboard or requests audio permissions—clipboard access happens only when you copy or paste.
- **Single-client control**: Only one client can control a session at a time. Opening a second display page preempts the first; the displaced page stops auto-reconnecting and shows **Session opened in another client** with a **Take back** button to reclaim control. Direct connections, Master task proxies, and agent proxies all follow this rule.

## Lifecycle and Error Handling

Status includes `starting`, `running`, `stopping`, `exited`, and `failed`. Sessions in starting, running, or stopping states occupy active quotas; exited or failed sessions do not occupy quotas but can still be viewed for logs or deleted.

You can set `idle_timeout` in integer seconds when creating a session:

- `-1` (default) disables idle timeout; a positive integer exits the application automatically once no client has been connected for that many seconds (`0`, other negative values, non-integers, and values above `4294967` are invalid).
- The timer starts when the session is ready with no connected clients, cancels when a client connects (new clients during preemption keep the session alive), and restarts after the last client disconnects. Connected sessions never time out for lack of keyboard/mouse activity, and management polling, detail views, or asset fetches do not count as client connections.

After an idle-timeout exit, the session stays listed as `exited` so you can inspect logs or delete the entry, while its quota slot and process resources are freed. With `-1`, closing the browser or dropping the network keeps the app running; with a finite timeout, reopening before expiry resumes it. Deleting a session, stopping the CMD service, or exiting UCAgent normally cleans up all owned Xpra processes, child processes, and temporary directories; existing sessions are not restored across service restarts.

Interface failures return structured diagnostics via `detail`:

```json
{
  "detail": {
    "error_code": "XPRA_SESSION_LIMIT",
    "message": "The maximum number of active Xpra sessions has been reached.",
    "next_action": "Delete an unused session or increase services.cmd.xpra.max_sessions."
  }
}
```

| Status Code | Typical Cause | Action |
| --- | --- | --- |
| 401 | Missing or incorrect CMD / Master credentials | Use authentication info from the current entry |
| 404 | Session does not exist or has been deleted | Refresh the list and open an existing session |
| 409 | Capacity limit reached or creation cancelled by a stop operation | Delete idle sessions, or retry creation |
| 422 | Invalid command, working directory, environment variable, or request field | Correct input based on diagnostics |
| 502 | Unable to connect to upstream Xpra | Check session status and logs, then reconnect |
| 503 | Missing program, terminal, HTML5 resources, or server capabilities; session not running | Install/configure running conditions based on diagnostics, or create a new session |
| 504 | Startup did not complete within the time limit | Check logs, fix the display environment, and adjust startup wait time if necessary |

Creation failure returns a queryable `session_id` and logs; if submission parameters are invalid or the program does not exist, a session ID may not be allocated yet. The management page and display page directly display the error reason and next steps.

## Master Proxy and Existing Terminals

When accessing via an existing Master CMD proxy, prepend `/task/{task_id}/cmd` or `/agent/{agent_id}/cmd` to the above addresses, for example:

```text
/task/{task_id}/cmd/api/xpra/
/agent/{agent_id}/cmd/api/xpra/sessions/{id}/view
```

The management page, HTML5 assets, and WebSocket use the same proxy prefix. The browser authenticates to Master, and Master supplies the child Agent's credentials to the upstream CMD service. HTTPS pages automatically use WSS; allow WebSocket Upgrade on any external reverse proxy.

Agents send CMD proxy credentials to the connected Master during registration and heartbeats. Master keeps them in memory for HTTP/WebSocket forwarding, without including them in the Agent list, details, or persisted Agent snapshots. After Master restarts, new heartbeats restore the upstream CMD credentials.

Existing terminals maintain an independent `/ws` service; Master maintains `/terminal/ws` and `/web-console/ws`. Xpra uses `/api/xpra/sessions/{id}/client/` under CMD; deleting, refreshing, or reconnecting Xpra does not take over the terminal connection nor terminate the terminal process.

## Full Runtime Integration Test

In a Linux environment with the project's full dependencies, picker, Verilator, Xpra server, official HTML5 resources, Xvfb, xterm, and xclock installed, run:

```bash
UCAGENT_RUN_XPRA_INTEGRATION=1 python -m pytest -q tests/test_api_xpra_full_runtime.py
```

The test builds a real DUT package from Adder RTL using Picker and Verilator, then loads the default workflow through the UCAgent CLI to verify CMD API and Xpra alongside both Web Terminal and Web Console modes—covering Console command execution, terminal I/O, authenticated Master proxying after heartbeat registration, GUI and Console session lifecycle, and process cleanup on clean exit.

It runs without requesting model work, and runs only when explicitly enabled; standard unit tests do not require a local Xpra server.

## Live and archived workspaces

On a running Sub, the initial directory and relative working directory are resolved inside its actual shared or isolated workspace. A Sub can access only its own attempt’s sessions. Its parent Super can manage all sessions it owns. Reopen Agents after a retry. From History, **Open copies in Xpra** creates a temporary directory containing only saved files or accepted, digest-verified artifacts. This does not launch a verification workflow. Changes in this directory are disposable. The viewer still runs local programs with the service account’s permissions. A working directory is not an OS sandbox. The serving Global or Master releases viewer processes and copies when it stops.

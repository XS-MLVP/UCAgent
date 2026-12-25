"""Terminal views for an operator with no local verification task."""

from ucagent.version import banner


def format_management_info(state, *, startup=False, interactive=True):
    """Render only the public listener information from the current Master console."""
    lines = [banner] if startup else []
    lines.append(f"Workspace: {state['workspace']}")
    for name in ("master", "cmd", "terminal"):
        endpoint = state["services"].get(name + "_api")
        if endpoint:
            address = endpoint["url"]
            if name == "master" and endpoint["tcp"]:
                if endpoint["host"] == "0.0.0.0":
                    address = f"http://127.0.0.1:{endpoint['port']}  (listening on {endpoint['host']}:{endpoint['port']})"
                if endpoint["sock"]:
                    address += f" | unix://{endpoint['sock']}"
            lines.append(f"{name} ready at {address}")
            if endpoint.get("started_at"):
                lines.append(f"  started at {endpoint['started_at']}")
    if startup and interactive:
        lines.append("Type 'help' for commands, 'status' for tasks and services, or 'tui' for the dashboard.")
    return "\n".join(lines)


def management_tui(session):
    """Display the management session and return to its Console on q or Ctrl+Q."""
    from rich.text import Text
    from textual.app import App, ComposeResult
    from textual.widgets import Button, Input, RichLog, Static
    from textual.binding import Binding
    from ucagent.runtime.control.controller import ControlError

    class Dashboard(App):
        BINDINGS = [Binding("ctrl+q", "quit", "Close TUI", priority=True),
                    Binding("ctrl+c", "cancel_input", "Clear input", priority=True)]

        def action_cancel_input(self):
            """No foreground task runs in the dashboard. Clear only the operator input."""
            self.query_one(Input).value = ""
        CSS = "Button {height: 1; border: none;} #tasks {height: auto; max-height: 60%;} RichLog {height: 1fr;}"

        def compose(self) -> ComposeResult:
            yield Button("Close TUI")
            yield Static("Connecting to Master…", id="tasks", markup=False)
            yield RichLog(wrap=True)
            yield Input(placeholder="help · master_api_list --queue · q to return")

        def on_button_pressed(self, event: Button.Pressed):
            """Close only the dashboard."""
            self.exit()

        def on_mount(self):
            """Show the banner once in the scrollable log, keeping the task list live."""
            self.query_one(RichLog).write(Text.from_ansi(banner.strip("\n")))
            self.refresh_tasks()
            self.set_interval(2, self.refresh_tasks)
            self.query_one(Input).focus()

        def refresh_tasks(self):
            if session.host.stopping.is_set():
                self.exit()
                return
            state = session.host.status()
            lines = [format_management_info(state),
                     f"Tasks {state['total_count']}   Queued {state['waiting_count']}   Resource limits {state['resources']}"]
            for row in state["tasks"]:
                progress = row["progress"]
                position = f" #{row['queue_position']}" if row.get("queue_position") else ""
                lines.append("  ".join([row["task_id"], row.get("dut_name") or "", row.get("workflow") or "",
                                         progress["state"] + position, row["client_id"], progress["reason"]]))
            self.query_one("#tasks", Static).update("\n".join(lines))

        def on_input_submitted(self, event: Input.Submitted):
            event.input.value = ""
            if event.value.strip() in {"q", "quit", "exit"}:
                self.exit()
                return
            try:
                result = session.execute_line(event.value)
                if result:
                    self.query_one(RichLog).write(session.format_result(result))
            except ControlError as error:
                self.query_one(RichLog).write(str(error))
            self.refresh_tasks()

    Dashboard().run()

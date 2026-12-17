"""Task panel widget for UCAgent TUI."""

from __future__ import annotations

import asyncio
import time

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.worker import Worker
from textual.widgets import Static

from ucagent.interfaces.terminal.presentation import format_mission, format_status


class TaskPanel(VerticalScroll):
    """Panel displaying mission tasks, changed files, and tool status."""

    def __init__(self, **kwargs) -> None:
        """Construct the mission view without acquiring any runtime resources."""
        super().__init__(**kwargs)
        self.border_title = "Mission"
        self._changed_files_worker: Worker[None] | None = None

    def compose(self) -> ComposeResult:
        """Compose the task panel content."""
        yield Static(id="mission-title", classes="section-title")
        yield Static(id="task-list")
        yield Static("\nChanged Files", classes="section-title")
        yield Static(id="changed-files")
        yield Static("\nTools Call", classes="section-title")
        yield Static(id="tool-status")
        yield Static(id="daemon-cmds")
        yield Static("\nStatus", classes="section-title")
        yield Static(id="status-summary")

    def on_mount(self) -> None:
        """Subscribe to layout changes and refresh the detached mission snapshot."""
        self.watch(self.app, "task_width", self._apply_task_width)
        self._apply_task_width(self.app.task_width)

    def _apply_task_width(self, value: int) -> None:
        """Apply the current splitter width once the widget has mounted."""
        if not self.is_mounted:
            return
        self.styles.width = value

    def update_snapshot(self, snapshot) -> None:
        """Render a shared panel snapshot and schedule at most one file scan."""
        mission = snapshot["mission"]
        self.query_one("#mission-title", Static).update(mission["mission_name"])
        lines = format_mission(mission, use_skills=snapshot["use_skills"])
        self.query_one("#task-list", Static).update(Text.from_ansi("\n".join(lines)))
        if self._changed_files_worker is None or self._changed_files_worker.is_finished:
            self._changed_files_worker = self._update_changed_files()
        tools = []
        for row in snapshot["tools"]:
            label = f"{row['name']}({row['call_count']})"
            tools.append(f"[yellow]{label}[/yellow]" if row["is_hot"] else label)
        self.query_one("#tool-status", Static).update(" ".join(tools))
        self._update_daemon_cmds()
        self.query_one("#status-summary", Static).update(Text(format_status(snapshot["statistics"])))

    @work(group="changed-files", exit_on_error=False)
    async def _update_changed_files(self) -> None:
        """Scan off the UI thread, then render results on the event loop."""
        from ucagent.util.functions import fmt_time_stamp, fmt_time_deta

        rows = await asyncio.to_thread(self.app.host.views.changed_files, 5)
        if not self.is_mounted:
            return
        changed_files = [(row["age_seconds"], row["mtime"], row["path"]) for row in rows]
        lines = []
        for delta, mtime, filename in changed_files:
            time_str = fmt_time_stamp(mtime)
            if delta < 180:
                time_str += f" ({fmt_time_deta(delta)})"
                lines.append(f"[green]{time_str}: {filename}[/green]")
            else:
                lines.append(f"{time_str}: {filename}")

        self.query_one("#changed-files", Static).update("\n".join(lines))

    def _update_daemon_cmds(self) -> None:
        """Update daemon commands section."""
        daemon_cmds = self.app.daemon_cmds
        if not daemon_cmds:
            self.query_one("#daemon-cmds", Static).update("")
            return

        from ucagent.util.functions import fmt_time_stamp, fmt_time_deta

        ntime = time.time()
        lines = ["\nDaemon Commands"]
        for operation in daemon_cmds:
            key = operation["started_at"] or operation["created_at"]
            cmd = operation["line"]
            lines.append(
                f"{cmd}: {fmt_time_stamp(key)} - {fmt_time_deta(ntime - key, True)}"
            )

        self.query_one("#daemon-cmds", Static).update(Text("\n".join(lines)))

"""Manage local child processes, auxiliary processes and diagnostic streams."""
from contextlib import ExitStack
import json
import logging
import subprocess
import tempfile
import threading

from ucagent.util.log_files import DiagnosticTail


def pipe_task_log(task_id, stream, output, channel, *, bounded=False):
    """Read fixed-size chunks for diagnostics and complete lines for external log files."""
    try:
        with stream:
            read = (lambda: stream.read(4096)) if bounded else stream.readline
            for text in iter(read, ""):
                output.write(text)
            output.flush()
    except (OSError, ValueError):
        logging.getLogger(__name__).warning("Task %s %s capture failed", task_id, channel, exc_info=True)


def start_local_process(task, env):
    """Run a resolved command, keeping configuration off the command line and logs."""
    super_task = task.get("agent_role") == "super"
    with ExitStack() as resources:
        descriptors = ()
        request = task.get("cli_args_structured", {})
        if request.get("worker"):
            worker = resources.enter_context(tempfile.TemporaryFile(mode="w+b"))
            worker.write(json.dumps(request["worker"]).encode("utf-8"))
            worker.seek(0)
            descriptors += (worker.fileno(),)
            env = {**env, "UCAGENT_WORKER_FD": str(worker.fileno())}
        if super_task or request.get("launch_config"):
            context = request["launch_config"]
            stream = resources.enter_context(tempfile.TemporaryFile(mode="w+b"))
            stream.write(json.dumps(context).encode("utf-8"))
            stream.seek(0)
            descriptors += (stream.fileno(),)
            env = {**env, "UCAGENT_LAUNCH_CONFIG_FD": str(stream.fileno())}
        if super_task:
            stdout = stderr = subprocess.PIPE
        else:
            # Inherit the files so the child can continue writing while Master restarts.
            stdout = resources.enter_context(open(task["stdout_log_path"], "ab"))
            stderr = resources.enter_context(open(task["stderr_log_path"], "ab"))
        process = subprocess.Popen(task["resolved_command"], cwd=task["workspace_dir"],
                                   stdout=stdout, stderr=stderr, text=True, bufsize=1, env=env,
                                   pass_fds=descriptors, start_new_session=True)
    runtime = {"process": process}
    if not super_task:
        return runtime
    try:
        for channel in ("stdout", "stderr"):
            output = DiagnosticTail()
            thread = threading.Thread(target=pipe_task_log, daemon=True,
                                      args=(task["task_id"], getattr(process, channel), output, channel),
                                      kwargs={"bounded": True}, name=f"task-{task['task_id']}-{channel}")
            runtime[channel + "_log"] = output
            runtime[channel + "_thread"] = thread
            thread.start()
    except BaseException:
        _stop_helper(process)
        close_execution_resources(runtime, None, 1)
        process.stdout.close()
        process.stderr.close()
        raise
    return runtime


def _stop_helper(process):
    """Stop a log collector or port forwarder and reap it after forced termination."""
    if process is None or process.poll() is not None:
        return
    try:
        process.terminate()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=1)
    except (OSError, subprocess.TimeoutExpired):
        logging.getLogger(__name__).warning("Could not stop an execution helper", exc_info=True)


def close_execution_resources(runtime, task, join_timeout):
    """Preserve bounded failure output after log readers finish and release their streams."""
    stop_event = runtime.get("log_stop_event")
    if stop_event is not None:
        stop_event.set()
    _stop_helper(runtime.get("log_process"))
    for process in runtime.get("port_forward_processes") or ():
        _stop_helper(process)
    for key in ("stdout_thread", "stderr_thread"):
        thread = runtime.get(key)
        if thread is not None and thread is not threading.current_thread() and thread.ident is not None:
            thread.join(timeout=join_timeout)
    if task and task.get("agent_role") == "super" and runtime.get("stderr_log") is not None:
        process = runtime.get("process")
        if process is not None and process.poll() not in (None, 0):
            task["launch_error"] = (runtime["stdout_log"].snapshot() + runtime["stderr_log"].snapshot())[-32768:]
    for key in ("stdout_log", "stderr_log"):
        stream = runtime.get(key)
        if stream is not None:
            try:
                stream.close()
            except OSError:
                logging.getLogger(__name__).warning("Could not close %s", key, exc_info=True)

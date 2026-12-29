"""Allocate and materialize task workspaces independently of launch interfaces."""
from pathlib import Path

from ucagent.core.task.profiles import DEFAULT_PREPARATION_TIMEOUT
from ucagent.runtime.workspace_preparation import PreparationJob, preparation_options
from ucagent.util.workspace_identity import allocate_task_workspace, write_workspace_identity, workspace_exclusions
from ucagent.util.persistence import DirectoryLease


def task_preparation(*, task_id, workspace, mode, workflow_ref, workflow, source, dut,
                     task_name=None, options=None, excluded_paths=(), selected_paths=None, launch=None, source_config=None, **job_options):
    """Build the same preparation job for synchronous CLI and queued Web tasks."""
    if mode not in {"single", "super"}:
        raise ValueError("Task preparation requires single or super mode")

    def claim(directory):
        """Hold execution ownership while declaring and preparing the allocated task."""
        lease = DirectoryLease(directory / ".ucagent/controller.lock")
        try:
            write_workspace_identity(directory, mode, dut, task_id=task_id,
                            workflow=workflow_ref, task_name=task_name, prepared=False)
        except BaseException:
            lease.close()
            raise
        return lease

    def publish(directory):
        """Commit readiness under the same controller lease as the validated inputs."""
        # A selected DUT file copied to config.yaml is data unless explicitly passed as --config.
        config_is_input = selected_paths is not None and directory / "config.yaml" in job.context.copied.values()
        # Record stable inputs while holding the preparation lease, even if no
        # Agent is ever constructed (cancelled queue, startup failure or Super).
        saved = {**launch, "config": str(job.context.copied[source_config])} if source_config else launch
        write_workspace_identity(directory, mode, dut, task_id=task_id, workflow=workflow_ref,
                        task_name=task_name, prepared=True, launch=saved, config_is_input=config_is_input,
                        has_source_selection=bool(job.context.source_categories),
                        resume_blocker=getattr(workflow, "resume_blocker", ""))

    source = Path(source).resolve()
    owned_paths = workspace_exclusions(Path(workspace).parent, ())
    excluded_paths = tuple(dict.fromkeys((*excluded_paths,
        *(path for path in owned_paths if not source.is_relative_to(path)))))
    job = PreparationJob(workflow, source, workspace, dut, options or {},
                         on_created=claim, on_ready=publish, managed=True, excluded_paths=excluded_paths,
                         selected_paths=selected_paths, **job_options)
    return job


def prepare_new_task(*, workspace_root, source, dut, workflow_ref, workflow,
                     task_name=None, options=None, timeout=DEFAULT_PREPARATION_TIMEOUT, progress=None):
    """Allocate one Single and finish its workflow preparation before launching it."""
    source = Path(source).expanduser().resolve(strict=True)
    if not source.is_dir():
        raise ValueError("DUT source must be a directory")
    from ucagent.runtime.task_store import TaskStore
    TaskStore.validate_workspace(workspace_root)
    preparation_options(workflow, options or {})
    task_id, target = allocate_task_workspace(workspace_root, dut, workflow_ref, task_name)
    job = task_preparation(task_id=task_id, workspace=target, mode="single",
        workflow_ref=workflow_ref, workflow=workflow, source=source, dut=dut,
        task_name=task_name, options=options, timeout=timeout, progress=progress,
        log_path=Path(workspace_root) / ".ucagent" / "preparation" / f"{task_id}.log")
    job.thread.start()
    try:
        while not job.done.wait(.2):
            pass
    except BaseException:
        job.cancelled.set()
        job.thread.join()
        raise
    if job.error:
        raise RuntimeError(f"Task {task_id} preparation failed; inspect {job.log_path}: {job.error}") from job.error
    return target

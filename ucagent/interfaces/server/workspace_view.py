"""Read-only workspace browsing shared by the CMD and Master APIs."""

from hashlib import sha256
import mimetypes
import os
from pathlib import Path
from urllib.parse import quote

from fastapi import HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from jinja2 import Template

from ucagent.core.workspace.files import WorkspaceAccessError, WorkspaceFiles, is_text_file


_MARKDOWN_EXTS = {".md", ".markdown"}
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico", ".bmp"}
_HTML_EXTS = {".html", ".htm"}
_VIEW_STYLES = ("share/ucagent-shell.css", "share/file-preview.css")
_THEME_SCRIPT = "share/ucagent-shell.js"


def register_workspace_view_routes(app, request_workspace, *, dependencies=(), raw_headers=None,
                                   private_directory=None, cmd_access=None):
    """Install read-only views for the workspace selected by the hosting API."""
    templates = Path(__file__).resolve().with_name("templates")
    file_template = Template((templates / "file_preview.html").read_text(encoding="utf-8"), autoescape=True)
    directory_template = Template((templates / "directory_view.html").read_text(encoding="utf-8"), autoescape=True)
    static = templates.with_name("static")
    # Keep the preview templates paired with the matching scripts and styles in browser caches.
    asset_urls = {
        path: f"/static/{path}?v={sha256((static / path).read_bytes()).hexdigest()[:16]}"
        for path in (_THEME_SCRIPT, *_VIEW_STYLES)
    }
    view_assets = {"theme_script": asset_urls[_THEME_SCRIPT],
                   "stylesheets": [asset_urls[path] for path in _VIEW_STYLES]}
    private_root = Path(private_directory).resolve() if private_directory is not None else None

    def is_private(path):
        """Identify server-private paths, including aliases through symlinks."""
        return private_root is not None and Path(path).resolve().is_relative_to(private_root)

    def view_target(files, path):
        """Validate the requested path and exclude server-private data."""
        target = files.path(path)
        if is_private(target):
            raise HTTPException(403, "This path is private to the server")
        return target

    @app.exception_handler(WorkspaceAccessError)
    async def workspace_error(request, error):
        """Translate workspace path and file operation errors at the HTTP boundary."""
        status = {"invalid_path": 403, "not_found": 404, "conflict": 409}.get(error.code, 400)
        return JSONResponse(status_code=status, content={"detail": str(error)})

    @app.exception_handler(PermissionError)
    async def permission_error(request, error):
        """Translate local filesystem permission errors to a forbidden response."""
        return JSONResponse(status_code=403, content={"detail": str(error)})

    @app.get("/api/file", summary="Read text file content", dependencies=dependencies)
    def read_file_api(request: Request, path: str = Query(...)):
        """Read text without creating LLM reference-file evidence."""
        files = WorkspaceFiles(request_workspace(request).root)
        if private_root is not None:
            view_target(files, path)
        return {"status": "ok", **files.read_text(path)}

    @app.get("/workspace", include_in_schema=False, dependencies=dependencies)
    @app.get("/workspace/", include_in_schema=False, dependencies=dependencies)
    def serve_workspace_root(request: Request):
        """Keep the raw workspace root linked to the dashboard."""
        return RedirectResponse(url=request.scope.get("actor_mount", "") + "/")

    @app.api_route("/workspace/{path:path}", methods=["GET", "HEAD"], dependencies=dependencies,
                   summary="Serve workspace file as static asset")
    def serve_workspace_file(path: str, request: Request):
        """Serve an existing in-workspace file through the shared path policy."""
        workspace = request_workspace(request)
        # Relative HTML assets need the saved task directory in the path, without a query string.
        first, separator, rest = path.partition("/")
        if (cmd_access is not None and cmd_access.task_root and not workspace.is_sub
                and separator and first.startswith("task-") and "@" in first):
            workspace = cmd_access.select(first)
            path = rest
        target = view_target(WorkspaceFiles(workspace.root), path)
        if not os.path.isfile(target):
            raise HTTPException(404, f"'{path}' not found or is a directory")
        media_type, _ = mimetypes.guess_type(target)
        if Path(target).suffix.lower() in _MARKDOWN_EXTS:
            media_type = "text/plain"
        return FileResponse(target, media_type=media_type or "application/octet-stream", headers=raw_headers)

    @app.api_route("/view", methods=["GET", "HEAD"], include_in_schema=False, dependencies=dependencies)
    @app.api_route("/view/{path:path}", methods=["GET", "HEAD"], include_in_schema=False, dependencies=dependencies)
    def preview_path(request: Request, path: str = ""):
        """List a directory, render a file, or redirect to a file's raw representation."""
        workspace = request_workspace(request)
        files = WorkspaceFiles(workspace.root)
        target = view_target(files, path)
        url = request.url
        mount = request.scope.get("actor_mount", "")
        if mount:
            # The public URL already binds this execution and actor. Replaying selectors is rejected.
            url = url.remove_query_params(["expected_client_id", "actor", "attempt"])
        query = "?" + url.query if url.query else ""
        if os.path.isdir(target):
            relative = Path(target).relative_to(files.root)
            parent = relative.parent.as_posix()
            parent_url = mount + "/view/" + quote("" if parent == "." else parent, safe="/") + query
            entries = [entry for entry in files.list_directory(path, regular_entries_only=True)
                       if not is_private(Path(files.root, entry["path"]))]
            for entry in entries:
                entry["url"] = mount + "/view/" + quote(entry["path"], safe="/") + query
            content = directory_template.render(
                path="/" + relative.as_posix() if relative.parts else "/",
                parent_url=parent_url if relative.parts else None, entries=entries, mount=mount, **view_assets,
            )
        else:
            if path.endswith("/") or not os.path.isfile(target):
                raise HTTPException(404, f"'{path}' not found or is a directory")
            raw_url = mount + "/workspace/" + quote(path, safe="/") + query
            extension = Path(target).suffix.lower()
            if extension in _MARKDOWN_EXTS:
                kind = "markdown"
            elif extension in _HTML_EXTS:
                kind = "html"
            elif extension in _IMAGE_EXTS:
                kind = "image"
            elif is_text_file(target):
                kind = "code"
            else:
                return RedirectResponse(raw_url)
            content = file_template.render(path=path, name=Path(path).name, kind=kind,
                                           extension=extension.lstrip("."),
                                           sub_root=workspace.relative, raw_url=raw_url, mount=mount, **view_assets)

        response = HTMLResponse(content, headers={"Cache-Control": "no-cache"})
        if request.method == "HEAD":
            response.body = b""
        return response

# Delete workspaces and development caches using Linux commands only.
# Pass paths as data, never interpolate user input into the shell program.
.PHONY: clean clean_cache force_workspace_cleanup
clean: private SHELL := /bin/bash
clean_%: private SHELL := /bin/bash
override export CLEAN_WORKSPACE := $(value WORKSPACE)
clean: private override export CLEAN_FORCE := $(if $(filter command,$(origin FORCE)),$(value FORCE))
override export CLEAN_LEGACY := $(strip $(foreach v,MULTI_WORKSPACE CWD FORMAL_CWD,$(if $(filter command environment,$(origin $(v))),$(v))))
# GNU Make 4.4.1 omits private pattern-specific variables from the recipe environment.
clean_%: override export CLEAN_NAME = $*

# Validate the normalized directory and every ancestor before allowing removal.
define workspace_checks
set -euo pipefail; \
repo=$$(pwd -P); home=$$(realpath -m -- "$${HOME:?}"); \
refuse() { echo "Cleanup refused: $$*"; exit 1; }; \
check_workspace() { \
	local path=$$1 parent=$$1; \
	if [[ $$path == / || $$home/ == "$$path/"* || $$repo/ == "$$path/"* || -e $$path/.git || \
	      ( -f $$path/Makefile && -f $$path/ucagent/__init__.py ) ]]; then \
		refuse "Refusing to delete a filesystem, home or repository root: $$path"; \
	fi; \
	while [[ -n $$parent ]]; do \
		[[ ! -L $$parent ]] || refuse "Workspace path must not contain symlinks: $$parent"; \
		parent=$${parent%/*}; \
	done; \
	[[ ! -e $$path || -d $$path ]] || refuse "Workspace is not a directory: $$path"; \
}; \
[[ -z $$CLEAN_LEGACY ]] || refuse "Unsupported cleanup variable(s): $$CLEAN_LEGACY. Use WORKSPACE instead."; \
[[ $$CLEAN_WORKSPACE =~ [^[:space:]] && $$CLEAN_WORKSPACE != *$$'\n'* ]] || refuse "Invalid workspace path"; \
case $$CLEAN_WORKSPACE in \
	'~'|'~/'*) CLEAN_WORKSPACE=$$HOME$${CLEAN_WORKSPACE:1} ;; \
	'~'*) account=$${CLEAN_WORKSPACE%%/*}; \
		base=$$(getent passwd -- "$${account:1}" | cut -d: -f6) || refuse "Unknown user: $$account"; \
		[[ $$base == /* ]] || refuse "Invalid home for $$account"; \
		CLEAN_WORKSPACE=$$base$${CLEAN_WORKSPACE#"$$account"} ;; \
esac; \
root=$$(realpath -ms -- "$$CLEAN_WORKSPACE"); \
resolved=$$(realpath -m -- "$$CLEAN_WORKSPACE"); \
[[ $$root == "$$resolved" ]] || refuse "Workspace path must not contain symlinks: $$CLEAN_WORKSPACE"; \
check_workspace "$$root"
endef

# Match directory_scope: lock ancestors first, then the target exclusively.
# lastpipe keeps the file locks in the deleting shell. Verify each inode after locking.
define cleanup_locks
hold_lock() { \
	local fd; \
	exec {fd}<"$$1"; \
	flock -n "$$2" "$$fd" || { echo "Workspace is in use: $$1"; exit 1; }; \
	[[ ! -L $$1 && $$1 -ef /proc/self/fd/$$fd ]] || { echo "Path changed during cleanup: $$1"; exit 1; }; \
}; \
lock_tree() { \
	local parent=$${1%/*}; \
	if [[ $$1 != / ]]; then lock_tree "$${parent:-/}" -s; fi; \
	hold_lock "$$1" "$$2"; \
}; \
check_removal() { \
	local blocked parent; \
	parent=$$(dirname -- "$$1"); \
	[[ -w $$parent && -x $$parent ]] || refuse "Cannot remove workspace from its parent: $$1"; \
	blocked=$$(find "$$1" -type d \( ! -readable -o ! -executable -o \( ! -writable ! -empty \) \) -print -quit); \
	[[ -z $$blocked ]] || refuse "Cannot clean protected directory: $$blocked. Restore its original permissions first."; \
}; \
lock_workspace() { \
	local lock; \
	shopt -s lastpipe; \
	lock_tree "$$1" -x; \
	find "$$1" ! -type d \( -name controller.lock -o -name writer.lock -o -name workspace.lock -o -name '*.import.lock' \) \
		-print0 | while IFS= read -r -d '' lock; do \
			[[ -f $$lock && ! -L $$lock ]] || refuse "Invalid runtime lease: $$lock"; \
			hold_lock "$$lock" -x; \
		done; \
}
endef

## Workspace cleanup
clean: ## Delete an idle WORKSPACE and development caches. FORCE=1 bypasses workspace locks
	@$(workspace_checks); \
	$(cleanup_locks); \
	if [[ -d $$root ]]; then \
		if [[ $$CLEAN_FORCE != 1 ]]; then lock_workspace "$$root"; fi; \
		check_removal "$$root"; \
		rm -rf -- "$$root"; echo "Removed workspace: $$root"; \
	else echo "Workspace already absent: $$root"; fi
	@$(MAKE) clean_cache

# Each subshell releases its directory locks before the next cache is processed.
# Check for embedded projects and environments both before and under the lock.
clean_cache: ## Remove development caches/build outputs, preserving projects and DUT sources
	@set -euo pipefail; \
	$(cleanup_locks); \
	repo=$$(pwd -P); \
	[[ -f Makefile && -f ucagent/__init__.py ]] || { echo "Not a UCAgent source repository: $$repo"; exit 1; }; \
	{ \
		printf '%s\0' "$$repo"/{.pytest_cache,__pycache__,UCAgent.egg-info,build,dist,site}; \
		for source in "$$repo"/{ucagent,tests}; do \
			if [[ -d $$source && ! -L $$source ]]; then \
				find "$$source" -type d \( -name .git -o -name .venv -o -name venv \) -prune -o \
					-type d -name __pycache__ -prune -print0 || exit 1; \
			fi; \
		done; \
	} | while IFS= read -r -d '' target; do ( \
		[[ -d $$target && ! -L $$target ]] || exit 0; \
		parent=$${target%/*}; \
		while [[ $$parent != "$$repo" ]]; do \
			[[ ! -L $$parent && ! -d $$parent/.ucagent && ! -f $$parent/pyvenv.cfg ]] || exit 0; \
			parent=$${parent%/*}; \
		done; \
		for pass in before locked; do \
			if [[ $$pass == locked ]]; then lock_tree "$$target" -x; fi; \
			marker=$$(find "$$target" \( -name .ucagent -o -name pyvenv.cfg \) -print -quit); \
			[[ -z $$marker ]] || exit 0; \
		done; \
		rm -rf -- "$$target"; echo "Removed development artifact: $$target"; \
	); done

# Check a declared task's identity and launch data before deleting its directory.
define check_task_identity
identity="$$target/.ucagent/workspace.json"; \
if [[ -e $$identity || -L $$identity ]]; then \
	[[ -f $$identity && ! -L $$identity && ! -L $$target/.ucagent ]] || refuse "Invalid project identity: $$identity"; \
	command -v jq >/dev/null || refuse "Install jq to verify $$identity"; \
	jq -es --arg root "$$target" 'length == 1 and (.[0] | \
		.version == 2 and .workspace == $$root and (.mode == "single" or .mode == "super") and \
		(.task_id | test("^task-[1-9][0-9]*$$")) and (.dut | test("^[A-Za-z0-9_$$-]+$$")) and \
		(.workflow | test("^[A-Za-z0-9._-]+:[A-Za-z0-9._-]+$$")) and \
		(.task_name == null or (.task_name | test("^(?!task-|[0-9]+$$)[A-Za-z0-9_-]{1,80}$$"; "i"))) and \
		((.workspace | split("/") | last) == ([.task_id, .dut, (.workflow | split(":")[]), (.task_name // empty)] | join("@"))) and \
		((if has("launch") then .launch else {} end) | \
			type == "object" and (keys - ["config","backend","applications","output","override"] == []) and \
			all(to_entries[] | select(.key == "config" or .key == "backend" or .key == "output"); .value | type == "string") and \
			(if has("applications") then (.applications | type == "array" and all(.[]; type == "string")) else true end) and \
			(if has("override") then (.override | type == "object" and \
				all(to_entries[]; .key == "multi.global.policy.workspace_roots" and \
					(.value | type == "array" and all(.[]; startswith("/"))))) else true end)))' \
		"$$identity" >/dev/null || refuse "Invalid or relocated project identity: $$identity"; \
fi
endef

force_workspace_cleanup:

clean_%: force_workspace_cleanup ## Delete a stopped WORKSPACE child by name or numbered task ID
	@$(workspace_checks); \
	$(cleanup_locks); \
	shopt -s nullglob; \
	name=$$CLEAN_NAME; \
	[[ -n $$name && $$name != . && $$name != .. && $$name != */* ]] || refuse "Expected a single directory name: $$name"; \
	task=$${name%%@*}; \
	if [[ $$task =~ ^task-[1-9][0-9]*$$ ]]; then \
		target=; \
		for path in "$$root/$$task@"*; do \
			[[ -d $$path || -L $$path ]] || continue; \
			[[ -z $$target ]] || refuse "Multiple workspace paths for $$task"; \
			target=$$path; \
		done; \
		[[ -n $$target ]] || { echo "Workspace already absent: $$root/$$task"; exit 0; }; \
		[[ $$name == "$$task" || $$name == "$${target##*/}" ]] || refuse "Task directory does not match: $$name"; \
	else target="$$root/$$name"; fi; \
	check_workspace "$$target"; \
	[[ -d $$target ]] || { echo "Workspace already absent: $$target"; exit 0; }; \
	lock_workspace "$$target"; \
	$(check_task_identity); \
	check_removal "$$target"; \
	rm -rf -- "$$target"; echo "Removed workspace: $$target"

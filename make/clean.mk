# Run the source checkout's cleanup code without loading site packages or writing bytecode.
.PHONY: clean clean_cache force_workspace_cleanup
override cleanup_cmd = $(PYTHON) -B -S -m ucagent.util.workspace_cleanup
override cleanup_workspace = --workspace='$(subst ','"'"',$(WORKSPACE))'

# An unsupported selector must never cause deletion of the default workspace.
ifneq ($(filter clean clean_task-%,$(MAKECMDGOALS)),)
$(foreach var,MULTI_WORKSPACE CWD FORMAL_CWD,$(if $(filter command environment,$(origin $(var))),$(error Unsupported cleanup variable $(var). Use WORKSPACE instead)))
endif

override cleanup_force :=
ifeq ($(origin FORCE),command line)
ifeq ($(value FORCE),1)
override cleanup_force := --force
endif
endif

## Workspace cleanup
clean: ## Delete WORKSPACE and development caches. FORCE=1 bypasses workspace locks
	@$(cleanup_cmd) clean $(cleanup_workspace) $(cleanup_force)

clean_cache: ## Remove Python caches, coverage reports and package builds
	@$(cleanup_cmd) cache

force_workspace_cleanup:

clean_task-%: force_workspace_cleanup ## Delete one stopped task by number or full task directory name
	@$(cleanup_cmd) task $(cleanup_workspace) --name='task-$(subst ','"'"',$*)'

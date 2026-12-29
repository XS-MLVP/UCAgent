# Validate command-line assignments before any selected recipe can touch a workspace.
# Environmental defaults and Make's internal variables are not user assignments.
override supplied_args := $(foreach v,$(.VARIABLES),$(if $(filter command,$(origin $(v))),$(v)))
override task_args := PYTHON CMD WORKSPACE SRC DUT APPLICATION TASK_NAME PREPARE_OPTIONS CFG OUTPUT BACKEND ARGS
override global_args := PYTHON WORKSPACE GLOBAL_PYTHON GLOBAL_UCAGENT GLOBAL_CONFIG GLOBAL_UI GLOBAL_DUT GLOBAL_SOURCE \
  GLOBAL_AGENT_MODE GLOBAL_APPLICATION GLOBAL_WORKFLOW GLOBAL_TASK_NAME GLOBAL_TASK_WORKFLOW GLOBAL_BACKEND \
  MAX_PARALLEL_SUBS GLOBAL_MAX_PARALLEL GLOBAL_MAX_RUNS GLOBAL_OVERRIDES GLOBAL_MCP_SERVER GLOBAL_PROMPT GLOBAL_ARGS
override swarm_args := ARGS SWARM_IMAGE SWARM_NETWORK SWARM_MASTER_SERVICE SWARM_MASTER_PORT SWARM_MASTER_PERSIST \
  SWARM_DOCKER_SOCK SWARM_MASTER_HOST SWARM_MASTER_WAIT_SECONDS SWARM_IS_COLIMA SWARM_COLIMA_SSH UCAGENT_MASTER_SOURCE \
  SWARM_DOCKER_SOCK_CHECK SWARM_MASTER_PERSIST_MKDIR

define check_args
$(if $(filter $(1),$(MAKECMDGOALS)),$(if $(filter-out $(2),$(supplied_args)),$(error Unsupported variable(s) $(filter-out $(2),$(supplied_args)) for $(filter $(1),$(MAKECMDGOALS)). Allowed variables are $(2))))
endef

$(call check_args,clean clean_task-%,PYTHON WORKSPACE FORCE)
$(call check_args,clean_cache init,PYTHON)
$(call check_args,all unittest,PYTHON NODE)
$(call check_args,refresh_%,PYTHON CWD GUIDE_DOC_CACHE)
$(call check_args,continue_%,PYTHON CMD CWD DUT APPLICATION CFG OUTPUT BACKEND ARGS)
$(call check_args,formal_%,PYTHON CMD WORKSPACE FORMAL_SOURCE_ROOT TASK_NAME ARGS)
$(call check_args,as_master,PYTHON CMD WORKSPACE ARGS)
$(call check_args,global global_%,$(global_args))
$(call check_args,swarm_%,$(swarm_args))
$(call check_args,test_multi_%,$(task_args) MAX_PARALLEL_SUBS)
$(call check_args,test_with_master_%,$(task_args) LOOP MASTER_IP)
$(call check_args,$(filter-out test_multi_% test_with_master_%,$(filter test_%,$(MAKECMDGOALS))),$(task_args) LOOP)

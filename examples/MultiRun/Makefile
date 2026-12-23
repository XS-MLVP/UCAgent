PYTHON ?= python3
.DEFAULT_GOAL := help
.PHONY: help clean api_mul mcp_mul

help:
	@echo "Use make api_mul or make mcp_mul. Use make clean to remove this example's output/."

clean:
	@PYTHONPATH="../..:$${PYTHONPATH}" $(PYTHON) -B -m ucagent.util.workspace_cleanup output '$(lastword $(MAKEFILE_LIST))'

ifneq ($(filter mcp_mul,$(MAKECMDGOALS)),)
APORT != bash -c '\
for try in $$(seq 1 100); do \
	cand=$$(shuf -i 2000-65000 -n 1); \
	if ! ss -ltn | awk '\''{print $$4}'\'' | grep -Eq "[.:]$${cand}$$"; then \
		echo $$cand; \
		exit 0; \
	fi; \
done; \
exit 1'

ifeq ($(strip $(APORT)),)
$(error Failed to find a free local port for MCP server)
endif

endif

# command to run MCP Adder server
MULTIRUN_ROOT ?= examples/MultiRun/output/api
mcp_cwd = examples/MultiRun/output/Adder_$(APORT)
mcp_cmd = make -C ../../ test_Adder LOOP= WORKSPACE=$(mcp_cwd)
ifw_cfg = ~/.iflow/settings.json
ifw_prt = 5000# original mcp port in iflow settings.json

bash_iflow_wait = while [ ! -f 'guide_doc/ut_environment.md' ]; do \
		sleep 5; \
	done;(sleep 10; tmux send-keys \`ucagent --hook-message cagent_init\`; sleep 1; tmux send-keys Enter)& \
	npx -y @iflow-ai/iflow-cli@latest -y


api_mul:
	tmux kill-session -t my_multi_api_session || true
	tmux new-session -d -s my_multi_api_session
	tmux send-keys -t my_multi_api_session:0.0 ". IFLOW_env.bash;make -C ../../ test_Adder BACKEND=langchain ARGS='--no-embed-tools --mcp-server-port -1' WORKSPACE=$(MULTIRUN_ROOT)" C-m
	tmux split-window -h -t my_multi_api_session:0.0
	tmux send-keys -t my_multi_api_session:0.1 "sleep 10; . IFLOW_env.bash;make -C ../../ test_Mux BACKEND=langchain ARGS='--no-embed-tools --mcp-server-port -1' WORKSPACE=$(MULTIRUN_ROOT)" C-m
	tmux attach-session -t my_multi_api_session


mcp_mul:
	# acquire an available local TCP port for the MCP server
	@echo "Selected MCP port: $(APORT)"
	tmux kill-session -t my_multi_mcp_session_$(APORT) || true

	# start mcp in tmux
	tmux new-session -d -s my_multi_mcp_session_$(APORT)
	tmux send-keys -t my_multi_mcp_session_$(APORT):0.0 "$(mcp_cmd) ARGS='--no-loop --override runtime_options.agent_model_enabled=False --mcp-server-port=$(APORT)'" C-m

	# copy iflow settings to CWD and modify port
	mkdir -p ../../$(mcp_cwd)/.iflow
	cp $(ifw_cfg) ../../$(mcp_cwd)/.iflow/settings.json
	sed -i "s/$(ifw_prt)\/mcp/$(APORT)\/mcp/" ../../$(mcp_cwd)/.iflow/settings.json

	# start iflow in another tmux pane
	tmux split-window -h -t my_multi_mcp_session_$(APORT):0.0
	tmux send-keys -t my_multi_mcp_session_$(APORT):0.1 "cd ../../$(mcp_cwd);$(bash_iflow_wait)" C-m
	tmux attach-session -t my_multi_mcp_session_$(APORT)


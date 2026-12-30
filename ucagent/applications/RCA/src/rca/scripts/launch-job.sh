#!/usr/bin/env bash
# Usage: bash launch-job.sh PROJECT JOB MODE
# Model connection settings come from the operator's authorized environment.
set -euo pipefail
umask 077
python_bin=${RCA_PYTHON:-python}
: "${RCA_WORKSPACE:?Set the independent campaign root}"
: "${UCAGENT_ROOT:?Set the official UCAgent source root}"
: "${RCA_CONFIG:?Set the single or multi configuration for this wave}"
[[ $# == 3 && $1 =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]*$ && $2 =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]*$ ]]
job="$RCA_WORKSPACE/$1/$2"
mode=$3
[[ $job == /* && $(realpath -e "$job") == "$job" && -f $job/prepared/claim.json && -f $RCA_CONFIG ]]
[[ ! -e $job/start && ! -e $job/work && ! -e $job/run.log && ! -e $job/launch.yaml ]]
export HOME="$job/home" CODEX_HOME="$job/codex" TMPDIR="$job/tmp" XDG_CACHE_HOME="$job/cache"
export MAKEFLAGS=-j1 CMAKE_BUILD_PARALLEL_LEVEL=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
export PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 PYTHONPATH="$UCAGENT_ROOT"
mkdir "$HOME" "$CODEX_HOME" "$TMPDIR" "$XDG_CACHE_HOME"
unset CODEX_THREAD_ID CODEX_SESSION_ID CODEX_CI CODEX_TOOL_CALL_ID CODEX_PERMISSION_PROFILE
case $mode in
    review)
        dut=$2
        seed=$("$python_bin" -c 'import json,sys;print(json.load(open(sys.argv[1]))["seed"])' "$job/prepared/claim.json")
        [[ $seed =~ ^[0-9]+$ && -f $job/prepared/evidence/index.json ]]
        options=(--multi --max-subs 1 --app rca:review --app toffee-ut --app rtl2spec --plugin dvspec
                 --override "runtime_options.ut_run_seed=$seed")
        ;;
    group)
        # The project directory is named after the HDL top for indexed groups.
        dut=$1
        seed=${RCA_GROUP_SEED:?Specify the archived group seed}
        [[ $seed =~ ^[0-9]+$ && -f $job/prepared/evidence/index.json ]]
        options=(--multi --max-subs 1 --app rca:group --app toffee-ut --app rtl2spec --plugin dvspec
                 --override "runtime_options.ut_run_seed=$seed")
        ;;
    trial|replay|edit|predict|challenge)
        dut=$("$python_bin" -c 'import json,sys;print(json.load(open(sys.argv[1]))["dut"])' "$job/prepared/claim.json")
        options=(--single --app "rca:$mode")
        if [[ $mode == trial || $mode == replay ]]; then
            seed=$("$python_bin" -c 'import json,sys;print(json.load(open(sys.argv[1]))["ut_run_seed"])' "$job/options.json")
            [[ $seed =~ ^[0-9]+$ ]]
            options+=(--app toffee-ut --override "runtime_options.ut_run_seed=$seed" --override runtime_options.ut_timeout=3600)
        fi
        if [[ $mode == trial ]]; then
            recipe=$("$python_bin" -c 'import json,sys
r=json.load(open(sys.argv[1]))["ut_native_build_recipe"]
if r["jobs"] != 1: raise ValueError("expected jobs=1")
print(json.dumps(r))' "$job/options.json")
            options+=(--override "runtime_options.ut_native_build_recipe=$recipe")
        fi
        ;;
    *) exit 2 ;;
esac
[[ $dut =~ ^[a-zA-Z_][a-zA-Z0-9_]*$ && -d $job/prepared/${dut}_RTL ]]
cp --no-clobber "$RCA_CONFIG" "$job/launch.yaml"
set -C
date -u +%s > "$job/start"
launch_rca_task() {
code=0
nice -n 15 "$python_bin" -m ucagent run "$job/prepared" --root "$job/work" --dut "$dut" \
    "${options[@]}" --config "$job/launch.yaml" --backend codex --model deepseek-flash \
    --mcp full --mcp-host 127.0.0.1 --mcp-port -1 --ui none --no-skills --embed-tools off \
    --exit-on-completion --loop > "$job/run.log" 2>&1 || code=$?
echo "$code" > "$job/run.exit"
date -u +%s > "$job/end"
exit "$code"
}
launch_rca_task

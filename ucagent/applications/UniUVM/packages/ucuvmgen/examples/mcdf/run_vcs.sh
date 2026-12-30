#!/usr/bin/env bash
set -euo pipefail

example_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
output_dir="$PWD/output"
mkdir -p "$output_dir"
project="$(mktemp -d "$output_dir/mcdf-example-XXXXXX")"
printf 'MCDF example project: %s\n' "$project"
cp -R "$example_dir"/{rtl,agents,fills,testbench.yaml,testplan.yaml} "$project/"

bench="$project/testbench.yaml"
plan="$project/testplan.yaml"
ucuvmgen testbench preview "$bench" --testplan "$plan"
ucuvmgen testbench check "$bench" --testplan "$plan"
ucuvmgen testbench generate "$bench" --testplan "$plan"

uvm_home="$(python -c 'from ucuvmgen.resources import uvm_home; print(uvm_home())')"
cd "$project/tb"
vcs -full64 -sverilog -timescale=1ns/1ps -top tb_top -f filelist.f \
  -CFLAGS -DVCS "$uvm_home/src/dpi/uvm_dpi.cc" -l compile.log

tests=(
  reg_reset_and_read_timing
  reg_write_fields_and_reserved
  packet_length_all_codes
  arbitration_priority_order_and_tie
  output_handshake_and_idle_gap
)
coverage_dbs=()
for test in "${tests[@]}"; do
  ./simv -no_save "+UVM_TESTNAME=${test}_test" +ntb_random_seed=1 \
    +UVM_TIMEOUT=100000,NO -cm_dir "${test}.vdb" -l "${test}.log"
  if ! grep -Eq '^UVM_ERROR[[:space:]]*:[[:space:]]*0[[:space:]]*$' "${test}.log" ||
     ! grep -Eq '^UVM_FATAL[[:space:]]*:[[:space:]]*0[[:space:]]*$' "${test}.log"; then
    printf 'UVM test failed. See %s/tb/%s.log\n' "$project" "$test" >&2
    exit 1
  fi
  coverage_dbs+=("${test}.vdb")
done

urg -dir "${coverage_dbs[@]}" -format text -report coverage-urg
printf 'MCDF results: %s/tb\n' "$project"

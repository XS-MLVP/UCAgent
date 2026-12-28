
# Test dependencies

CI runs the framework and ToffeeUT suites separately on Ubuntu with Python 3.11
and 3.12. Each job uses three pytest-xdist workers, keeps each file on one worker,
and reports skipped tests and the ten slowest steps. The Node.js 22 suite runs once.
`make unittest PYTHON=python` runs the framework and JavaScript suites locally.

To reproduce the parallel Python jobs from the repository root:

```sh
python -m pytest -q -ra -n 3 --dist=loadfile --durations=10 tests
export TOFFEE_UT_EXPECTED_SRC="$PWD/ucagent/applications/ToffeeUT/src"
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD:$TOFFEE_UT_EXPECTED_SRC" \
  python -m pytest -q -ra -n 3 --dist=loadfile --durations=10 ucagent/applications/ToffeeUT/tests
```

For ToffeeUT, `TOFFEE_UT_STRESS=1` expands the coverage fixtures to 32,000 review
rows and 500,000 counters. CI uses this scale on Python 3.12 for pushes to `main`
and manual runs. Pull requests exercise the same bounds and review checks with
512 rows and 32,768 counters.

Install the project dependencies before running tests. Missing required Python
dependencies remain installation errors. Optional external runtimes are checked
before the tests that need them and produce a skip when unavailable:

| Tests | Optional prerequisites |
| --- | --- |
| Real Xpra runtime | Linux, working Xpra, Xvfb and xpra-html5 assets |
| Full CLI/Xpra runtime | Also picker, Verilator, CMake, Make, a C++ compiler, SWIG, xterm, xclock and Bash |
| Graphical waveform runtime | Also Tk in the Python interpreter running pytest |
| ToffeeUT generated FST fixtures | `vcd2fst` on `PATH` (included with GTKWave on Debian/Ubuntu). Check `command -v vcd2fst`, then rerun the ToffeeUT suite above to see any remaining skips |
| Browser acceptance | Playwright, the requested browser executable and its native libraries; Xpra browser tests also need the external server URL and password |
| Coverage provider integration | Toffee's `code_coverage` and VCS provider modules; these tests use a session substitute and do not require Verdi |
| Live USDB queries | Configured UVS simulator plus working `usdbaccess` and `dap` in the UVS/UVD installations |
| Built documentation | All themes, extensions and plugins from `docs/requirements-docs.txt`; PDF checks also need Pandoc |
| Make integration | Make; the Swarm recipe tests substitute Docker, HTTP and the clock |

Real runtime and browser tests retain their opt-in environment variables listed
in each test module. Opting in does not bypass dependency checks. Xpra HTML5
resources are checked under the installation prefixes; for a custom resource
root, set Xpra's `XPRA_RESOURCES_DIR` to the directory containing `www/index.html`.

The normal API and Xpra lifecycle tests use isolated executable/session
substitutes and continue to run without a real Xpra server. Missing-tool and
error-diagnostic unit tests also continue to run. Once preflight succeeds,
application assertions and unexpected runtime failures must fail the test;
they must not be converted into skips.

## Runtime command tests

When a public command changes, update `fixtures/runtime/command_contract.json`
and run `python -m pytest -q tests/test_runtime_contract.py tests/test_commands.py`.
Each canonical command records its source file in `owner` and its registry owner
in `dispatch`. Aliases resolve to the same command. Review new command references
before adding their paths and markers to `reference_files`.

# Lemmas Capability Plugin (`ucagent-lemmas`)

`lemmas` is a bundled **capability plugin** (`kind="plugin"`, `workflows=()`) under `ucagent/plugins/Lemmas/`. It provides orthogonal hardware constraint lemmas and bridges external lemma/specification packages to any UCAgent application (`toffee-ut`, `formal`, `rtl2spec`, `design-with-ppa`, `act4`).

## What It Provides

- **Built-in Tier 0 (`core-rtl@0.1.0`)**: 21 domain- and ISA-agnostic synchronous RTL constraint lemmas (handshake hold/exact-once, reset cleanliness, one-hot/index hygiene, queue/FIFO consistency, arbiter fairness, sticky errors, pipeline valid/payload alignment, and CDC/X-prop/FSM-safe handoff tags).
- **Plugin Discovery (`ucagent.lemma_packs`)**: discovers external domain/protocol lemma packs without hard dependencies and loads them only when explicitly opted into.
- **Skill Bridge (`ucagent.skill_packages`)**: mounts bundled `SKILL.md` collections from installed external packages into UCAgent's `ListSkill` (with no-symlink checks) and exposes section-level reads.
- **Shared MCP Tool (`QueryLemmas`)**: available to any workflow when `lemmas` is enabled (`--plugin lemmas` or `plugin.selectors: [lemmas]`).
- **Anti-Self-Waiver Validator**: `validate_lemma_disposition()` rejects waivers that justify behavior solely from current RTL implementation.

## Installing External Packages

```bash
# Optional Tier-1 CPU/Cache/Interconnect/ISA/SoC lemma packs (Apache-2.0, 19 packs / 227 lemmas)
pip install uca-lemma-soc

# Optional official CC-BY-4.0 RISC-V specification PDF bundle (8 PDFs)
pip install uca-lemma-riscv-spec
```

Verify discovery:

```bash
ucagent --list-plugins
ucagent --validate-plugin lemmas
```

## Using in Workflows

- **With `toffee-ut:ut`** (automatically consumes `ucagent_lemmas`):
  ```yaml
  runtime_options:
    ut_lemma_packs: [cache]           # opt into installed Tier-1 packs; empty [] loads Tier 0 only
    ut_lemma_layers: [ut, formal]     # optional best_layer filter; omit/null to show full [Layer] column
    ut_analysis_sources: [clues/dut_clues.json]  # optional quasi-spec clues (never basis: confirmed)
  ```
- **With any other application (`formal`, `rtl2spec`, etc.)**:
  Enable `plugin.selectors: [lemmas]` and configure `runtime_options.lemma_packs` / `runtime_options.lemma_layers`; agents can call `QueryLemmas(lemma_ids=[...])` or `QueryLemmas(skill="uca-lemma-soc", section="2")`.

## Trust Boundary

- Lemmas and `ut_analysis_sources` clues are **never** staged into `inputs/` and **never** counted toward `basis: confirmed` requirements.
- Official normative PDFs (such as `uca-lemma-riscv-spec path riscv-aia`) belong in `inputs/` / `runtime_options.ut_documents` as normative reference sources.

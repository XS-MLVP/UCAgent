
# Lemmas Capability Plugin (`ucagent-lemmas`)

`lemmas` is a bundled **capability plugin** (`kind="plugin"`, `workflows=()`) under `ucagent/plugins/Lemmas/`. It provides orthogonal hardware constraint lemmas and bridges external lemma/specification packages to any UCAgent application (`toffee-ut`, `formal`, `rtl2spec`, `design-with-ppa`, `act4`).

## What It Provides

- **Built-in Tier 0 (`core-rtl@0.1.0`)**: 21 domain- and ISA-agnostic synchronous RTL constraint lemmas (handshake hold/exact-once, reset cleanliness, one-hot/index hygiene, queue/FIFO consistency, arbiter fairness, sticky errors, pipeline valid/payload alignment, and CDC/X-prop/FSM-safe handoff tags).
- **Plugin Discovery (`ucagent.lemma_packs`)**: discovers external domain/protocol lemma packs without hard dependencies and loads them only when explicitly opted into.
- **Skill Bridge (`ucagent.skill_packages`)**: mounts bundled `SKILL.md` collections from installed external packages into UCAgent's `ListSkill` (with no-symlink checks) and exposes section-level reads.
- **Shared MCP Tool (`QueryLemmas`)**: available to any workflow when `lemmas` is enabled (`--plugin lemmas` or `plugin.selectors: [lemmas]`).
- **Waiver screening**: `validate_lemma_disposition()` checks evidence length and common self-justifying phrases. Reviewers still need to verify the cited upstream, configuration or protocol evidence.

## Installing External Packages

```bash
# Optional Tier-1 CPU/Cache/Interconnect/ISA/SoC lemma packs (Apache-2.0, 19 packs / 227 lemmas)
pip install uca-lemma-soc

# Optional official CC-BY-4.0 RISC-V specification PDF bundle (8 PDFs)
pip install uca-lemma-riscv-spec
```

The standalone `ucagent-lemmas` and `ucagent-toffee-ut` distributions require `UCAgent>=2.8.0,<4.0.0`. Verify the plugin and the optional pack catalog separately:

```bash
ucagent --list-plugins
ucagent --validate-plugin lemmas
uca-lemma-soc packs
```

## Using in Workflows

- **With `toffee-ut:ut`** (automatically consumes `ucagent_lemmas`):
  ```yaml
  runtime_options:
    ut_lemma_packs: [cache]           # opt into installed Tier-1 packs; empty [] loads Tier 0 only
    ut_lemma_layers: [ut, formal, static]  # omit/null for all layers
  ```
- **With any other application (`formal`, `rtl2spec`, etc.)**:
  Enable `plugin.selectors: [lemmas]` and configure `runtime_options.lemma_packs` / `runtime_options.lemma_layers`; agents can call `QueryLemmas(lemma_ids=[...])` or `QueryLemmas(skill="uca-lemma-soc", section="2")`.

## Discovery and coverage review

Each `ucagent.lemma_packs` entry-point name must match the `pack_id` of its provider's directory. Discovery indexes names, recommendations use manifest metadata, and only selected packs need card YAML. Duplicate IDs and overrides of `core-rtl` are invalid. Unchanged parsed files are reused; a changed local file is revalidated. A missing card lookup lists `unloaded_packs` without scanning their bodies.

`UTProject(action="lemmas", lemma_view="candidates")` shortlists by sampled RTL and current profile. Optional `candidate_signals` and `candidate_features` on built-in cards are positive hints only. Omit the view for the configured layer index; use `lemma_view="all"` during coverage review to revisit every loaded card including static checks. Explicit IDs remain expandable in every layer.

Each `APPLIES` disposition names `targets` and explains why the rule applies and its exceptions do not. Instantiate each target in a TestPlan checkpoint using `lemma` and `target`, optionally alongside a functional `requirement`. A failed comparison and verified waveform for that checkpoint can establish an RTL defect independently of a functional requirement. `lemma_results` tracks current full-run evidence across all targets; a reasoned handoff to another layer remains unverified. See `guide_doc/ut_contracts.md`.

## Trust Boundary

- Official normative PDFs (such as `uca-lemma-riscv-spec path riscv-aia`) belong in `inputs/docs/` or the explicit `runtime_options.ut_documents` selection.

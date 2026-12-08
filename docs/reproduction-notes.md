# Reproduction notes

## What is reproduced, and what is not

**Reproduced (same harness family):**

- Claude Code's native agent loop: `TaskCreate/TaskGet/TaskUpdate/TaskList/TaskStop`, `Agent`
  (with `subagent_type`, `model`, `run_in_background`, `isolation`), `SendMessage`, background
  agents, context compaction, `Skill`, `Workflow`.
- Subagents can delegate further, share the parent task list, write files, and be resumed; these
  are native behaviours, not a reimplementation.
- The `search_tools` MCP interface and the gpt-oss-style page format.
- The verbatim task prompt (only `/workspace/proof.md` is rewritten to `proof.md`).

**Not reproducible:**

- The internal build's system prompt (the dataset redacts it; the local Claude Code 2.1.269
  prompt is the closest available) and its tool descriptions.
- The original web index. Three local tiers replace it; see `search-engine.md`.
- The original model (codenamed Hy4). This reproduction uses GLM 5.4 / GLM Flash as requested.
- Linux `/workspace`; the runs use Windows native paths.

## Default harness on HYM001

| run | subagents | similarity | struct | spawn | judge |
|---|---:|---:|---:|---:|---|
| default prompts | 3 | 0.483 | 0.70 | 1.00 | GLM 0.99 / DeepSeek 0.99 — solved |

Both proofs prove the statement for all k≥3, not only k≥9; the DeepSeek review notes only a
cosmetic undefined `Q(0)` in the vacuous `h=0` cases.

The delegation and source notes are always present; they are not a switch. The model decides
whether to delegate on a given problem. On HYM001 it chose to compute first and delegate the
literature + audit afterwards, so `seq/phase` stay below the reference while `spawn/struct` reach
the reference's shape.

## What the score does and does not mean

`similarity` is a structural metric against **pass_01**, not a correctness metric. The reference's
pass_01 route is not universal: HYM006, HYM031, HYM071, HYM090 and HYM097 ran with zero subagents,
while HYM114 used 16. A fixed scripted workflow can score higher on the
subagent-heavy problems and score worse on the solo ones. This repository leaves delegation to
the model's per-problem judgment.

## Operational notes

- **Timeouts.** The reference pass_01 durations range from 21 min (HYM031) to ~529 min
  (HYM041). A single 90-minute cap is not enough for the long ones: HYM002 hit the cap at 90 min
  with 270 model calls and no submitted proof (the reference took 187 min). Batch runs should use
  per-problem caps (e.g. 60–90 min for short, 180–300 min for long).
- **Retries.** The GLM endpoint occasionally drops a long judge request; `judge.py` retries 4×
  with backoff.
- **Judge model.** GLM 5.4 and DeepSeek v4-pro are both used for the final verdicts; the
  same-model judge on HYM001 agreed with the cross-model judge (solved / solved).
- **Session size.** A full run's session JSONL and subagent transcripts are large; `runs/` is
  not committed.

## Open items

- `open/find` replay is now exact for the reference's own windows and find queries (page cache
  v2). The next run exercises it; HYM002's first two attempts were stopped because the cache
  kept only the first window per page.
- The local corpus stores full text: `build_library.py --backfill` replaces abstract-only rows
  with arXiv HTML → ar5iv HTML → PDF text; `--problem HYM002` upgrades one problem's papers in
  minutes, the whole 11k corpus in hours.
- Decide per-problem delegation (`auto` vs `off`) for the 52-problem batch, and per-problem
  timeouts.
- The `visit` extractor uses GLM Flash with thinking disabled; the reference used its own model.

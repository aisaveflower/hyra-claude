# hyra-claude

**A reproduction of the Claude Code harness inside Hyra — Tencent Hunyuan's automated research
system — for the Hy4 model's HYM140 runs. Uses the locally installed Claude Code v2.1.269 and
deepseek-flash . Recommended models: gpt5.6/6.2 or deepseek-flash. GLM 5.4 is a bit unstable in practice — it often gets
stuck in endless thinking loops, ignores the prompt, and refuses to dispatch subagents.**

> These are ongoing, open-ended research questions. They remain unsolved and should not be
> interpreted as established findings or resolved issues.

- Hyra research-agent blog: **<https://hy.tencent.com/research/hyra>**
- Original release (trajectories, HyProver code, models): **<https://github.com/Tencent-Hunyuan/Hyra-results>**
- HYM140 results: **<https://github.com/Tencent-Hunyuan/Hyra-results/tree/main/AI4Science/Results%20of%20benchmark%20HYM140>**
- Hy4 trajectory release: **<https://github.com/Tencent-Hunyuan/Hyra-results/releases/tag/hym140-hy4-trajectories>**
- Reference dataset used here: `hymath52-hy4-trajectories` (52 problems × 8 runs, 416 trajectories)

## Naming: the system is Hyra; Hy4 is the model

Short answer: the automated research system is **Hyra**. The public release says so directly:
“**Hyra** is an autonomous research agent developed by Tencent Hunyuan.” Its first release applied
Hyra to open problems in mathematics.

Three names are easy to conflate:

- **Hyra** — the automated research system (Tencent Hunyuan's autonomous research agent). This is
  the system name.
- **HyProver** — Hyra's multi-agent workflow for pure mathematics (conjecture proposal, proof
  review, dependency notebook); it contributed 13 additional HYM140 solutions.
- **Hy4** — the *model* used for the 52 one-shot HYM140 runs (8 attempts per problem, 296/416
  passing, 396 submitted proofs). Hy4 is not the system; this reproduction uses GLM 5.4 instead.

The Claude Code runner itself has **no separate product name** in the release. The dataset
describes those runs as “Hy4 (one-shot, 8 independent runs per problem, Claude Code agent with
Python/shell execution, subagents, and web search)”. In other words, the Claude Code wrapper is
part of Hyra's first release and is simply the harness in which the Hy4 model was run. This
repository uses “the Hy4 Claude Code harness” only as shorthand for that runner.

**Model used in this reproduction: GLM 5.4, not Hy4.** Hy4 weights/API were not used. The main
agent runs on `glm-5.4[1m]` and the cheap subagents on `glm-5.3-flash[1m]`; every result reported
in this repository was produced by those models.Recommended models: gpt5.6/6.2 or deepseek-flash. GLM 5.4 is a bit unstable in practice — it often gets
stuck in endless thinking loops, ignores the prompt, and refuses to dispatch subagents.

## What the original system is

Tencent Hunyuan's release is **Hyra**, an autonomous research agent; its mathematics results are
published as **HyMath / HYM140**, a benchmark of 140 open problems. The 52-problem trajectory
release reproduced here is the **Hy4 model's one-shot runs inside Hyra's Claude Code harness**.

The trajectories show that those Hy4 runs were executed inside **Claude Code**. The subagent
system prompt is public (the authors stated it) and begins:

> You are an agent for Claude Code, Anthropic's official CLI for Claude...

The tool surface is Claude Code's: `TaskCreate/TaskGet/TaskUpdate/TaskList/TaskStop`,
`Agent` with `subagent_type`/`model`/`run_in_background`/`isolation`, `SendMessage`, `Bash`,
`Read/Write/Edit`, `Skill`, `Workflow`, plus an `mcp__search_tools__search/open/find/visit`
server. The dataset redacts the internal system prompt and tool descriptions, but not the
subagent prompt or the tool-call transcripts.

## What this repository does

It does **not** rewrite the harness. It starts the real local **Claude Code v2.1.269**, gives it
the original task prompt, and adds only the missing `search_tools` MCP server:

```
run.py
  └─ claude -p <original task prompt>          (local Claude Code, clean per-run config)
       ├─ native tools: Bash/Read/Write/Edit/Task*/Agent/SendMessage/Skill/Workflow
       ├─ MCP "search_tools": search / open / find / visit
       └─ session JSONL + subagent JSONLs
            └─ cc_to_trajectory.py -> trajectory.json -> compare.py / judge.py
```

Model routing is the requested substitution (the reference model, Hy4, is not run here):

| reference | this reproduction |
|---|---|
| Hy4 model (main agent; not used) | **GLM 5.4** (`glm-5.4[1m]`) |
| opus / sonnet / haiku subagents | GLM 5.4 / **GLM Flash** (`glm-5.3-flash[1m]`) |
| original web index | local arXiv full-text corpus + replay caches + live scholarly APIs |

The search layer has three tiers: (1) an exact replay cache of the reference's own search result
pages, `open` windows and `find` pages; (2) a local arXiv FTS5 corpus (13,274 ids, 13,199 with
full text); (3) live OpenAlex/Crossref/arXiv/OEIS/StackExchange/zbMATH/Wikipedia fallbacks.
`open`/`find` replay the reference's windows byte-for-byte when the model asks for the same page
and location; new queries get the local/live result.

## Tested problems (truthful status)

Completed and independently judged (GLM 5.4 referee; HYM001 also cross-checked with DeepSeek
v4-pro):

| problem | reference pass_01 | judge | structural similarity |
|---|---|---|---|
| HYM001 | 85 min, 166 calls, 3 subagents | **solved** 0.99 (DeepSeek 0.99) | 0.483 |
| HYM002 | 187 min, 348 calls, 4 subagents | **solved** 0.93 | **0.535** |
| HYM036 | 85 min, 205 calls, 3 subagents | **solved** 0.95 | 0.424 |
| HYM090 | 57 min, 27 calls, 0 subagents | **solved** 0.93 (disproof) | 0.437 |

The delegation and source-reading notes are now part of the default prompt for every run; there
is no per-run switch. Whether to spawn subagents remains the model's judgment on each problem.

- **In progress:** HYM071 (the reference pass_01 solved this in 81 min, 0 subagents).
- **Queued, not yet run:** HYM006, HYM052, HYM109, HYM040, HYM015.
- The plan is a total of ten problems; no result is claimed for the queued ones.

The similarity number is a *structural* comparison with the reference pass_01 route, not a
correctness measure. The proofs are graded independently by `judge.py`, which sees only the
problem and the submitted proof.

## Reproduce

Full step-by-step Windows install (Claude Code, GLM endpoint, dataset, libraries, caches, first
run, batch) is in **[docs/install.md](docs/install.md)**.

Short version:

```bash
git clone https://github.com/aisaveflower/hyra-claude.git
cd hyra-claude
python -m venv .venv && .venv\Scripts\activate
pip install -r requirements.txt

# Claude Code + an Anthropic-compatible endpoint (GLM 5.4 / Flash by default)
npm install -g @anthropic-ai/claude-code
# put ANTHROPIC_BASE_URL / ANTHROPIC_AUTH_TOKEN in %USERPROFILE%\.claude\settings.json

python scripts/fetch_dataset.py --zip D:\data\hymath52-hy4-trajectories-public.zip
set HY4_DATASET=D:\data\hymath52-hy4-trajectories\problems

python build_library.py --extract pass01
python build_library.py --manifest pass01 --db library\GLOBAL_P1\library.sqlite --lanes 8
python build_library.py --backfill --db library\GLOBAL_P1\library.sqlite --lanes 8
python build_search_cache.py --all --pass pass_01 --fresh
python build_page_cache.py  --all --pass pass_01 --fresh

python run.py --problem HYM001 --out runs\HYM001 ^
  --library-db library\GLOBAL_P1\library.sqlite --prefer data\reference_pass01.json ^
  --effort high --max-minutes 120 --agent-stall-minutes 10
python judge.py runs\HYM001
```

Only one run may be active at a time: `runs/.active-run` is a PID lock, so a second `run.py`
refuses to start. A batch queue runs sequentially:

```bash
python scripts/run_batch.py HYM006 HYM052 HYM109 HYM040 HYM015 --max-minutes 180 --effort high
```

**The reproduction is unchanged by the optional Lean tooling.** `lean_verify/` and
`run.py --lean` are an off-by-default extra for checking finite computational claims; the
default run does not ask the model for Lean code.

## Layout

```
hyra-claude/
├─ run.py                       # drive local claude, generate per-run MCP config, convert session
├─ mcp_search/                  # search_tools: server, browser, arXiv FTS5 library
├─ build_library.py             # arXiv corpus + full-text backfill
├─ build_search_cache.py        # reference search-result replay cache
├─ build_page_cache.py          # reference open windows + find pages + visit answers
├─ cc_to_trajectory.py          # Claude Code JSONL -> trajectory.json
├─ compare.py / judge.py        # structural score against pass_01 / independent referee
├─ scripts/fetch_dataset.py     # download/extract hymath52-hy4-trajectories
├─ scripts/run_batch.py         # sequential batch: backfill -> run -> judge
├─ problems/                    # 52 original task prompts
├─ data/reference_*.json        # arXiv ids per problem / per pass
├─ docs/                        # install, architecture, search engine, reproduction notes
├─ examples/HYM001/             # proof + score + two judge verdicts
└─ lean_verify/                 # optional Lean 4 + Mathlib checks
```

Not committed (rebuildable): `library/` (~1.5 GB full-text corpus), `runs/`, replay caches,
raw PDFs/HTML, credentials. See `NOTICE.md`.

## Known limits

- The internal Hy4 system prompt and tool descriptions are redacted in the public dataset; the
  local Claude Code 2.1.269 prompt is the closest available substitute.
- The original web index is not reproducible; three local tiers replace it (exact replay for the
  reference's own queries, local arXiv full text, live scholarly APIs otherwise).
- Hy4 is not available; GLM 5.4 / GLM Flash are used as requested.
- The runs use Windows-native paths; the reference used Linux `/workspace`.
- Of 13,274 reference arXiv ids, 75 have no HTML, ar5iv conversion, or extractable PDF and remain
  abstracts; the list is `library/GLOBAL/unavailable.tsv` after building.

## License

MIT for this repository. The reference dataset and third-party material keep their own terms;
see [NOTICE.md](NOTICE.md).

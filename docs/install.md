# Install and run

This page starts from a clean Windows machine: install the dependencies, build the local retrieval
corpus, run one problem, then run problems sequentially. All commands are executed from the
repository root.

## 0. Prerequisites

| Component | Version / notes |
|---|---|
| Windows | 10/11 (tested with native Windows paths) |
| Python | 3.11 (`py -3.11 --version`) |
| Git | any recent version |
| Node.js + npm | used to install Claude Code; Node 18+ |
| Claude Code | v2.1.x (tested with 2.1.269) |
| Model API | any Anthropic-compatible endpoint; this project defaults to Zhipu GLM 5.4 / GLM Flash |
| Disk | pass_01 corpus ~0.3 GB; all 13,274 papers ~1.5 GB; runs and results extra |

No GPU is required; there is no local inference beyond the retrieval tools.

## 1. Install and check Claude Code

```bat
npm install -g @anthropic-ai/claude-code
claude --version
```

On Windows, `claude` may be a `claude.CMD` wrapper that Python's `CreateProcess` cannot start.
`run.py` resolves the native executable next to it automatically:

```bat
dir "%APPDATA%\npm\node_modules\@anthropic-ai\claude-code\bin\claude.exe"
```

If your path differs:

```bat
set CLAUDE_EXE=C:\path\to\claude.exe
```

## 2. Get the code and Python dependencies

```bat
git clone https://github.com/aisaveflower/hyra-claude.git
cd hyra-claude
py -3.11 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

`requirements.txt` contains the MCP server, HTTP client, HTML/PDF parsing and tokenizer
dependencies.

## 3. Configure the model endpoint

Scripts read the token from the environment or from the existing
`%USERPROFILE%\.claude\settings.json`; nothing is written into this repository.

Option A: put it in `settings.json` (recommended; Claude Code uses the same file):

```json
{
  "env": {
    "ANTHROPIC_BASE_URL": "https://open.bigmodel.cn/api/anthropic",
    "ANTHROPIC_AUTH_TOKEN": "your token"
  }
}
```

Option B: set it in the current shell:

```bat
set ANTHROPIC_BASE_URL=https://open.bigmodel.cn/api/anthropic
set ANTHROPIC_AUTH_TOKEN=your token
```

Optional variables are documented in `.env.example`: `CLAUDE_EXE`, `HY4_DATASET`,
`HY4_LIBRARY_ROOT`, `HY4_PROXY`, `HY4_VISIT_MODEL`.

> **System and model names.** The automated research system is **Hyra** (Tencent Hunyuan's
> autonomous research agent). Its pure-mathematics workflow is **HyProver**. **Hy4** is the model,
> not the system name; the public release does not give the Claude Code runner a separate name.
> This repository does **not** use the Hy4 model: the main agent is **GLM 5.4** and the cheap
> subagents are **GLM Flash**.

## 4. Download the reference trajectories

The public `hymath52-hy4-trajectories` release is about 700 MB and contains 52 problems × 8 passes
of trajectories, prompts and reviews:

```bat
python scripts\fetch_dataset.py --zip D:\data\hymath52-hy4-trajectories-public.zip
```

The script prints the value to export:

```bat
set HY4_DATASET=D:\data\hymath52-hy4-trajectories\problems
```

You can also use `--url https://.../hymath52-hy4-trajectories-public.zip`. The 52 prompts in
`problems/` let a run start without the dataset, but `compare.py` and `judge.py` need
`HY4_DATASET`.

## 5. Build the local arXiv full-text corpus

### 5.1 pass_01 (the 52-problem comparison; 2,162 papers)

```bat
python build_library.py --extract pass01
python build_library.py --manifest pass01 --db library\GLOBAL_P1\library.sqlite --lanes 8
python build_library.py --backfill --db library\GLOBAL_P1\library.sqlite --lanes 8
```

### 5.2 all eight passes (13,274 papers; optional)

```bat
python build_library.py --extract all
python build_library.py --manifest all --db library\GLOBAL_P1\library.sqlite --lanes 8
python build_library.py --backfill --db library\GLOBAL_P1\library.sqlite --lanes 8
```

Notes:

- Full text comes from `arxiv.org/html/<id>`, then `ar5iv.labs.arxiv.org/html/<id>`, then
  `arxiv.org/pdf/<id>` (pdftotext). The corpus stores extracted text, not raw PDFs or LaTeX.
- `--backfill` upgrades old papers that were stored as title + abstract; it is resumable.
- The full corpus measured 13,199 / 13,274 full texts (99.4%); the remaining 75 have no usable
  HTML, ar5iv page, or extractable PDF.
- Use `GLOBAL_P1` for the 52-problem reproduction; use the all-pass database when a wider retrieval
  pool is wanted.

## 6. Build the replay caches

```bat
python build_search_cache.py --all --pass pass_01 --fresh
python build_page_cache.py  --all --pass pass_01 --fresh
```

- `search_cache` stores the reference search-result pages.
- `page_cache` stores every `open` window, the true `of N`, and the reference's own `find` pages.
- `--fresh` keeps pass_01 only, so windows from other passes cannot leak into the comparison.
- For all eight passes, use `--pass all` and omit `--fresh` (or merge afterwards).

## 7. Test the search engine without model budget

```bat
python test_search_soak.py --problem HYM001 --library-db library\GLOBAL_P1\library.sqlite --prefer data\reference_pass01.json --searches 30 --open-every 3 --mcp-calls 20
```

It exercises `search/open/find/visit` continuously and reports library hits, empty results,
errors and latency.

## 8. Run one problem

```bat
python run.py --problem HYM001 --out runs\HYM001 ^
  --library-db library\GLOBAL_P1\library.sqlite ^
  --prefer data\reference_pass01.json ^
  --effort high --max-minutes 120 --agent-stall-minutes 10
```

`run.py`:

- creates an isolated `runs\HYM001\claude-config` (no global CLAUDE.md, skills or plugins)
- starts the local Claude Code with the `search_tools` MCP server; main model GLM 5.4, subagents
  GLM Flash
- converts the session JSONL into `trajectory.json` and computes structural similarity to pass_01
- writes `metadata.json` and `score.json` when the run ends

Judge the result:

```bat
python judge.py runs\HYM001
```

Output:

```
runs\HYM001\
├─ workspace\proof.md        final proof
├─ final_answer.md           copy of the proof
├─ trajectory.json           main + subagent tracks
├─ score.json                structural similarity to pass_01
├─ judge.json                referee verdict
├─ metadata.json             model calls, tools, duration, Lean (if enabled)
└─ stream.jsonl, run.log
```

Run one problem at a time. `runs\.active-run` is a PID lock: a second `run.py` refuses to start.

## 9. Run a batch sequentially

```bat
python scripts\run_batch.py HYM006 HYM052 HYM109 HYM040 HYM015 --max-minutes 180 --effort high
```

For each problem it runs, in order:

1. `build_library.py --backfill --problem <PID>`: fetch full text for that problem's papers
   (usually 1–3 minutes)
2. `run.py`: the full run (`--agent-stall-minutes 10` guards against a stuck subagent)
3. `judge.py`: the referee

The queue waits for `runs\.active-run` to be released, so it can be queued behind a running
problem.

## 10. Troubleshooting

**`claude` fails to start / CreateProcess error**  
Point `CLAUDE_EXE` at the native `claude.exe`, not at `claude.CMD`.

**Model HTTP 500 / stuck subagent**  
The GLM endpoint intermittently returns HTTP 500. The stock client retries ten times with
exponential backoff (~9 minutes), and a foreground subagent can wait forever. The repository sets:

- `CLAUDE_CODE_MAX_RETRIES=5`, `API_TIMEOUT_MS=300000`, stream first-byte/idle timeouts
- `--agent-stall-minutes 10`: kill the run after a subagent makes no `task_progress` for ten
  minutes, keeping `proof.md`
- do not run several problems in parallel; 500s become much more frequent

**Dataset not found**  
`compare.py`, `judge.py` and the build scripts read `HY4_DATASET`; `scripts\fetch_dataset.py`
prints the correct value.

**Web fetch fails**  
The default proxy is `http://127.0.0.1:7897`; set `HY4_PROXY=` for a direct connection. arXiv may
rate-limit; the builders back off automatically.

**MCP tools do not appear**  
Check that the generated `claude-config\mcp.json` points `search_tools` at the current Python and
`PYTHONPATH`. The server must not write logs to stdout (it would break JSON-RPC).

## 11. Optional: Lean 4 checks (not part of the reproduction)

The reproduction does **not** enable Lean by default. For an extra check of finite computations:

```bat
python run.py --problem HYM002 --out runs\HYM002 --lean ...
python lean_verify\run_lean.py --file runs\HYM002\workspace\verify.lean --out runs\HYM002\lean.json
```

Set `HY4_LEAN_PROJECT` to the local Lean 4 + Mathlib project. `lean_verify\README.md` has details.
Lean verifies the finite computational skeleton; it does not replace the mathematical proof and
does not affect `compare.py`.

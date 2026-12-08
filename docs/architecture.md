# Architecture

## What runs where

```
run.py
  └─ claude -p <problem prompt>        (local Claude Code, GLM 5.4 via the Anthropic-compatible endpoint)
       ├─ native tools: Bash / Read / Write / Edit / Task* / Agent / SendMessage / Skill / Workflow
       ├─ MCP server "search_tools"    (mcp_search/server.py, stdio)
       │    └─ search / open / find / visit
       └─ session JSONL + subagent JSONLs
            └─ cc_to_trajectory.py  ->  trajectory.json
                 └─ compare.py      ->  score.json
                 └─ judge.py        ->  judge.json
```

`run.py` deliberately does **not** rewrite the harness. The original Hy4 model ran in Claude Code's
agent loop (the subagent system prompt, publicly stated by the authors, says so), so the reproduction starts the real local
Claude Code and only adds the missing `search_tools` MCP server.

## Per-run isolation

Every run gets its own directory:

```
runs/<PID>/
├─ workspace/                 cwd of the agent; proof.md is written here
├─ claude-config/            CLAUDE_CONFIG_DIR (clean: no global CLAUDE.md/skills/plugins)
│   ├─ settings.json         model routing, effort, permissions
│   ├─ .claude.json          onboarding state
│   ├─ mcp.json              generated per run; absolute paths are not committed
│   └─ projects/…/<session>.jsonl
│       └─ <session>/subagents/agent-*.jsonl
├─ stream.jsonl              stdout of `claude -p --output-format stream-json`
├─ run.log                   stderr
└─ final_answer.md / score.json / judge.json / trajectory.json
```

The clean `CLAUDE_CONFIG_DIR` is important: the user-level `~/.claude/CLAUDE.md` in this machine
contains an unrelated integration note that would otherwise be injected into every prompt.

## Trajectory conversion

`cc_to_trajectory.py` groups the split `assistant` entries by `message.id` (one API response can
be rendered as several entries: thinking, text, tool_use) and emits the
`trajectory.json`:

- main track: `isSidechain: false`
- subagent tracks: `<session>/subagents/agent-*.jsonl`, one per subagent
- tool calls: `tool_use` blocks; results: matching `tool_result`; `Agent` results also carry
  `agentId`, `resolvedModel`, `totalTokens`
- model calls keep text/thinking/token usage for the `narration` and `thinking` components

## Scoring

`compare.py` compares the candidate's main track with the Hy4 **pass_01** reference:

- `seq` (0.25): LCS over the tool labels
- `phase` (0.15): LCS over coarse phases (TASK/SPAWN/SHELL/WEB/FILE)
- `struct` (0.20): a 10-item checklist derived from the reference's typical route
- `dist` (0.15): cosine of tool-count vectors (all/main/subagent)
- `spawn`, `sub_mix`, `narration`, `thinking`: the remaining 0.25

`judge.py` is independent of the score: it asks a strict referee whether the submitted proof is a
complete correct solution, and writes `solved` / `partial` / `not_solved`.

## Policies

`run.py` appends three harness-level notes to the stock system prompt by default:

- `TASK_HARNESS` — use the task tools the reference used (TaskCreate/TaskGet/TaskUpdate).
- `DELEGATION_POLICY` — the Agent tool exists; whether to delegate is the model's judgment.
- `SOURCE_POLICY` — a search snippet is not evidence; open/find the primary source.

There is no per-run delegation switch: every run sees the same notes. The notes do not force a
route; they make the reference's tool discipline available to the model. `TASK_HARNESS` can be
omitted with `--no-task-prompt` for an exact stock-harness probe.

# HYM001 example

One complete reproduction run, `runs/HYM001_opt`, kept as a small example. The full session and
logs are **not** committed (see `.gitignore`); this directory keeps the proof, the score and the
two independent judge verdicts, plus the structured `trajectory.json`.

## Run

- model: `glm-5.4[1m]`; cheap subagents: `glm-5.3-flash[1m]`
- policies: default prompts (task harness + delegation note + source discipline)
- 28.4 min, 195 model calls, 281 tool calls, **3 subagents** (2 literature + 1 audit)
- `proof.md`: 14 KB; proves Wu's Conjecture 1, in fact for all k≥3

## Files

| file | content |
|---|---|
| `proof.md` | the submitted proof |
| `score.json` | `compare.py` against the reference pass_01 |
| `judge_glm.json` | GLM 5.4 referee |
| `judge_deepseek.json` | DeepSeek v4-pro cross-referee |
| `metadata.json` | model calls, tools, tokens, duration |
| `trajectory.json` | main + 3 subagent tracks, tools/args/results, model calls |

## Score (reference pass_01)

```
overall similarity 0.483
seq .36  phase .47  struct .70  dist .50  spawn 1.00  sub_mix .57  narration .59  thinking .00
```

The reference used 166 model calls and 3 subagents on this problem; this run used 195 calls and
3 subagents but a different order: the model computed first, then delegated the literature and
the audit, whereas the reference delegated first and audited later. That order difference is what
lowers `seq/phase`.

## Judges

- GLM 5.4: **solved**, confidence 0.99, no main gap.
- DeepSeek v4-pro: **solved**, confidence 0.99, notes only a cosmetic undefined `Q(0)` in the
  vacuous `h=0` cases.

## Known gap

The reference read sources heavily with `open`/`find` (100/46 on HYM001); this run used
`visit` 55 times and `open/find` 0/1. `SOURCE_POLICY` has been added to the harness for the next
runs; this example predates that alignment.

## Reproduce

```bash
python run.py --problem HYM001 --out runs/HYM001
python judge.py runs/HYM001
# cross-check with an independent DeepSeek judge: see docs/reproduction-notes.md
```

Requires the local arXiv corpus (or `--no-library`) and the search/page replay caches; see the
top-level README.

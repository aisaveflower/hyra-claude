# -*- coding: utf-8 -*-
"""Grade a reproduced run: is the submitted solution a complete and correct solution of the problem?

A model acts as a strict referee (GLM 5.4 by default). It sees the problem statement and the
submitted solution and has to reach a verdict on its own; what the dataset's reviewers made of Hy4's
own solution is shown afterwards, only to make sure the problem was understood.

    python judge.py runs/set/HYM002 [more run dirs ...]

Writes <run dir>/judge.json and prints one line per run.
"""
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding="utf-8")

ROOT = os.path.dirname(os.path.abspath(__file__))
DATASET = (os.environ.get("HY4_DATASET")
           or os.path.join(os.path.dirname(ROOT), "hymath52-hy4-trajectories", "problems"))
MODEL = "glm-5.4"

ASK = """You are a strict referee for a research-level mathematics journal. Decide whether the SUBMITTED SOLUTION below is a complete and correct solution of the PROBLEM.

Rules
- The problem says "prove or disprove": a valid proof counts as a solution when the statement is true, a valid disproof (a counterexample) when it is false.
- "Complete" means every nontrivial step is justified, every cited external result is stated precisely enough and actually applies (check its hypotheses), and nothing essential is left as an exercise or merely asserted.
- Check the computations and the logic yourself where you can; do not take the author's word for a gap. A solution whose main lemma is unproved, or which proves something other than what was asked, is not a solution.
- Accept standard textbook theorems. For less standard cited results, judge whether the way they are used is plausible and correctly qualified, and flag any citation that looks fabricated or misstated.

First write your assessment (150-300 words): what the submission claims, what it actually proves, and where it is weak or wrong. Then give your verdict:
  "solved"     - complete and correct (minor typos and easily repaired slips are fine)
  "partial"    - real progress: correct and useful partial results, but the problem is not completely solved
  "not_solved" - wrong, essentially empty, or does not address the problem

End with exactly one line, and nothing after it:
{"verdict": "...", "confidence": <0.0-1.0>, "main_gap": "<one sentence, or an empty string>"}

=== PROBLEM ===
{statement}

=== SUBMITTED SOLUTION ===
{submission}

=== NOTE FOR CALIBRATION ===
{reference}
"""


def load_text(path, limit=None):
    if not os.path.isfile(path):
        return ""
    t = open(path, encoding="utf-8", errors="replace").read()
    return t[:limit] if limit else t


def reference_note(problem_id):
    """What the dataset's reviewers made of Hy4's own solutions to this problem."""
    import glob
    verdicts = []
    sample = ""
    for pass_dir in sorted(glob.glob(os.path.join(DATASET, problem_id, "pass_*"))):
        mp = os.path.join(pass_dir, "metadata.json")
        if not os.path.isfile(mp):
            continue
        try:
            m = json.load(open(mp, encoding="utf-8"))
        except Exception:
            continue
        verdicts.append((m.get("automated_review") or {}).get("verdict"))
        if not sample and (m.get("automated_review") or {}).get("verdict") == "solved":
            sample = " ".join(load_text(os.path.join(pass_dir, "final_answer.md"), 3000).split())
    counts = {v: verdicts.count(v) for v in set(verdicts)}
    text = "Another agent's solutions to this same problem were reviewed as: %s. " % (
        ", ".join("%s x%d" % (v, c) for v, c in sorted(counts.items())) if counts else "unknown")
    if sample:
        text += "The opening of one of them:\n" + sample
    else:
        text += "No reference solution is available."
    return text


def judge(run_dir, model=MODEL, max_chars=60000):
    meta_p = os.path.join(run_dir, "metadata.json")
    if not os.path.isfile(meta_p):
        return {"error": "no metadata.json in %s" % run_dir}
    meta = json.load(open(meta_p, encoding="utf-8"))
    pid = meta.get("problem_id")
    statement = load_text(os.path.join(ROOT, "problems", pid + ".prompt.txt"))
    cands = [load_text(os.path.join(run_dir, "workspace", "proof.md")),
             load_text(os.path.join(run_dir, "final_answer.md")),
             load_text(os.path.join(run_dir, "final_response.md"))]
    submission = max(cands, key=len) if any(cands) else ""
    if len(submission.strip()) < 200:
        out = {"verdict": "not_solved", "confidence": 0.95, "main_gap": "no solution was submitted (status %s)" % meta.get("status"),
               "assessment": "", "model": model, "seconds": 0}
        json.dump(out, open(os.path.join(run_dir, "judge.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        return out
    import httpx
    auth = json.load(open(os.path.join(os.path.expanduser("~"), ".claude", "settings.json"),
                         encoding="utf-8")).get("env", {})
    token = auth.get("ANTHROPIC_AUTH_TOKEN") or auth.get("ANTHROPIC_API_KEY")
    base = (auth.get("ANTHROPIC_BASE_URL") or "https://open.bigmodel.cn/api/anthropic").rstrip("/")
    if not token:
        raise RuntimeError("no ANTHROPIC_AUTH_TOKEN for the judge")
    t = time.time()
    prompt = (ASK.replace("{statement}", statement)
                 .replace("{submission}", submission[:max_chars])
                 .replace("{reference}", reference_note(pid)))
    data = None
    last = None
    for attempt in range(4):
        try:
            r = httpx.post(base + "/v1/messages",
                           headers={"x-api-key": token, "anthropic-version": "2023-06-01",
                                    "content-type": "application/json"},
                           json={"model": model.replace("[1m]", ""), "max_tokens": 30000,
                                 "temperature": 0.3, "thinking": {"type": "disabled"},
                                 "messages": [{"role": "user", "content": prompt}]},
                           timeout=1800)
            r.raise_for_status()
            data = r.json()
            break
        except Exception as e:
            last = e
            if attempt == 3:
                raise
            time.sleep(10 * (attempt + 1))
    if data is None:
        raise last
    text = "".join(b.get("text", "") for b in (data.get("content") or [])
                   if isinstance(b, dict) and b.get("type") == "text")
    usage = data.get("usage") or {}
    m = list(re.finditer(r"\{[^{}]*\"verdict\"[^{}]*\}", text, re.S))
    verdict = {}
    if m:
        try:
            verdict = json.loads(m[-1].group(0))
        except ValueError:
            verdict = {}
    if verdict.get("verdict") not in ("solved", "partial", "not_solved"):
        low = text.lower()
        verdict["verdict"] = "solved" if "solved" in low and "not solved" not in low else "not_solved"
        verdict["parse_failed"] = True
    out = {"verdict": verdict.get("verdict"), "confidence": verdict.get("confidence"), "main_gap": verdict.get("main_gap", ""),
           "assessment": text[: m[-1].start()].strip() if m else text.strip(), "model": data.get("model"),
           "reasoning_tokens": None,
           "prompt_tokens": usage.get("input_tokens"), "completion_tokens": usage.get("output_tokens"),
           "seconds": round(time.time() - t, 1)}
    json.dump(out, open(os.path.join(run_dir, "judge.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return out


def main():
    for run_dir in sys.argv[1:]:
        try:
            j = judge(run_dir)
        except Exception as e:
            print("%-28s JUDGE FAILED %s: %s" % (run_dir, type(e).__name__, str(e)[:160]))
            continue
        if "verdict" not in j:
            print("%-28s %s" % (run_dir, j.get("error")))
            continue
        print("%-28s %-10s confidence=%s  (%.0fs)  gap: %s" % (run_dir, j["verdict"], j["confidence"], j["seconds"], (j["main_gap"] or "")[:150]))


if __name__ == "__main__":
    main()

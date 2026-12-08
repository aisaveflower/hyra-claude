# -*- coding: utf-8 -*-
"""Run the Claude Code reproduction over a set of problems and collect the scores.

    python run_set.py --problems HYM001,HYM002 --out runs/set
    python run_set.py --problems all --skip-done --out runs/set --budget-millions 50

One problem at a time: each Claude Code session owns an MCP server and a 1M-context model, and
two at once would only fight over the same rate limit.  Every finished problem is appended to
<out>/results.tsv; a 402 (no balance) stops the batch.
"""
import argparse
import glob
import json
import os
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

ROOT = os.path.dirname(os.path.abspath(__file__))
DATASET = (os.environ.get("HY4_DATASET")
           or os.path.join(os.path.dirname(ROOT), "hymath52-hy4-trajectories", "problems"))
COLS = ["problem", "status", "submitted", "minutes", "model_calls", "tool_calls", "subagents",
        "prompt_M", "reasoning_M", "similarity", "seq", "phase", "struct", "dist", "thinking",
        "judge", "confidence", "main_gap"]


def log(msg, out):
    line = "%s  %s" % (time.strftime("%H:%M:%S"), msg)
    print(line, flush=True)
    with open(os.path.join(out, "progress.log"), "a", encoding="utf-8") as f:
        f.write(line + "\n")


def read_json(path, default=None):
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return default if default is not None else {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--problems", default="all")
    ap.add_argument("--out", default=os.path.join(ROOT, "runs", "set"))
    ap.add_argument("--model", default="glm-5.4[1m]")
    ap.add_argument("--flash", default="glm-5.3-flash[1m]")
    ap.add_argument("--max-minutes", type=float, default=90)
    ap.add_argument("--library-db", default="", help="global corpus library.sqlite")
    ap.add_argument("--prefer", default=(os.path.join(ROOT, "data", "reference_pass01.json")
                                        if os.path.isfile(os.path.join(ROOT, "data", "reference_pass01.json"))
                                        else os.path.join(ROOT, "library", "reference_pass01.json")))
    ap.add_argument("--budget-millions", type=float, default=0.0)
    ap.add_argument("--skip-done", action="store_true")
    ap.add_argument("--no-judge", action="store_true")
    a = ap.parse_args()

    out = os.path.abspath(a.out)
    os.makedirs(os.path.join(out, "logs"), exist_ok=True)
    if a.problems == "all":
        problems = sorted(os.path.basename(p)[:6]
                          for p in glob.glob(os.path.join(ROOT, "problems", "HYM*.prompt.txt")))
    else:
        problems = [p.strip() for p in a.problems.split(",") if p.strip()]
    results = os.path.join(out, "results.tsv")
    spent = 0.0
    stop = None
    for pid in problems:
        if stop:
            log("%s skipped: %s" % (pid, stop), out)
            continue
        run_dir = os.path.join(out, pid)
        meta_p = os.path.join(run_dir, "metadata.json")
        if a.skip_done and os.path.isfile(os.path.join(run_dir, "trajectory.json")):
            meta = read_json(meta_p)
            if meta.get("status") != "running":
                log("%s already done; skipped" % pid, out)
                continue
        log("running %s" % pid, out)
        t = time.time()
        logp = os.path.join(out, "logs", pid + ".log")
        cmd = [sys.executable, os.path.join(ROOT, "run.py"),
               "--problem", pid, "--out", run_dir,
               "--model", a.model, "--flash", a.flash,
               "--max-minutes", str(a.max_minutes), "--no-compare"]
        if a.library_db:
            cmd += ["--library-db", os.path.abspath(a.library_db), "--prefer", os.path.abspath(a.prefer)]
        with open(logp, "a", encoding="utf-8") as f:
            rc = subprocess.call(cmd, cwd=ROOT, stdout=f, stderr=subprocess.STDOUT)
        log("%s finished in %.0f min (rc %s)" % (pid, (time.time() - t) / 60, rc), out)
        logtext = open(logp, encoding="utf-8", errors="replace").read() if os.path.isfile(logp) else ""
        if "insufficient_balance" in logtext or "Error code: 402" in logtext:
            stop = "no balance (402)"
        meta = read_json(meta_p)
        if not meta:
            log("%s: no metadata; skipped" % pid, out)
            continue
        tokens = meta.get("tokens") or {}
        spent += tokens.get("prompt", 0) / 1e6
        row = {"problem": pid, "status": meta.get("status"),
               "submitted": meta.get("submitted_answer"),
               "minutes": round((meta.get("duration_seconds") or 0) / 60, 1),
               "model_calls": meta.get("model_calls"), "tool_calls": meta.get("tool_calls"),
               "subagents": meta.get("subagents"),
               "prompt_M": round(tokens.get("prompt", 0) / 1e6, 2),
               "reasoning_M": round(tokens.get("reasoning", 0) / 1e6, 3)}
        score = read_json(os.path.join(run_dir, "score.json"))
        if not score:
            try:
                import compare
                compare.report(run_dir, os.path.join(DATASET, pid, "pass_01"), append=False)
                score = read_json(os.path.join(run_dir, "score.json"))
            except Exception as e:
                row["similarity"] = "scoring failed: %s" % type(e).__name__
        if score:
            comp = score.get("components") or {}
            row.update({"similarity": score.get("overall"), "seq": comp.get("seq"),
                        "phase": comp.get("phase"), "struct": comp.get("struct"),
                        "dist": comp.get("dist"), "thinking": comp.get("thinking")})
        if not a.no_judge and meta.get("submitted_answer"):
            try:
                import judge
                j = judge.judge(run_dir)
                row.update({"judge": j.get("verdict"), "confidence": j.get("confidence"),
                            "main_gap": (j.get("main_gap") or "")[:300]})
            except Exception as e:
                row.update({"judge": "judge failed: %s" % type(e).__name__})
        elif not a.no_judge:
            row["judge"] = "not_solved (no submission)"
        new = not os.path.exists(results)
        with open(results, "a", encoding="utf-8") as f:
            if new:
                f.write("\t".join(COLS) + "\n")
            f.write("\t".join(str(row.get(c, "")) for c in COLS) + "\n")
        log("%s: status=%s similarity=%s judge=%s | total %.1fM prompt tokens" % (
            pid, row.get("status"), row.get("similarity"), row.get("judge"), spent), out)
        if a.budget_millions and spent >= a.budget_millions:
            stop = "token budget reached"
    log("batch done: %d problems, %.1fM prompt tokens%s" % (
        len(problems), spent, (" (stopped: %s)" % stop) if stop else ""), out)


if __name__ == "__main__":
    main()

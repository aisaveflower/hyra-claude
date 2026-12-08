# -*- coding: utf-8 -*-
"""Score how closely a reproduced run follows the Hy4 reference trajectory.

usage: python compare.py runs/<id> [--ref <hy4 pass dir>] [--no-append]

The reference and the candidate are converted to the same structure (tracks -> ordered tool
calls), then compared on: the main agent's tool sequence, its phase sequence, a structural
checklist, the tool mix, the number of subagents, the subagents' tool mix, narration, waits
and parallelism.  Each component is in [0, 1]; the overall score is a weighted mean.
"""
import argparse
import json
import math
import os
import re
import sys
from collections import Counter
from datetime import datetime

ROOT = os.path.dirname(os.path.abspath(__file__))
DATASET = (os.environ.get("HY4_DATASET")
           or os.path.join(os.path.dirname(ROOT), "hymath52-hy4-trajectories", "problems"))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
import build_tool_chain as btc  # noqa: E402

WEB = ("search", "open", "find", "visit")
CANON = {"mcp__search_tools__search": "search", "mcp__search_tools__open": "open",
         "mcp__search_tools__find": "find", "mcp__search_tools__visit": "visit"}
WEIGHTS = {"seq": 0.25, "phase": 0.15, "struct": 0.20, "dist": 0.15, "spawn": 0.05,
           "sub_mix": 0.05, "narration": 0.05, "thinking": 0.10}


def canon(name):
    if name in CANON:
        return CANON[name]
    m = re.match(r"mcp_+search_tools_+(search|open|find|visit)$", name or "")   # a call with a mistyped name
    return m.group(1) if m else name


def label(t):
    n = canon(t["name"])
    a = t.get("args") or {}
    if n == "TaskUpdate":
        return "TaskUpdate." + str(a.get("status"))
    return n


def load_candidate(run_dir):
    return json.load(open(os.path.join(run_dir, "trajectory.json"), encoding="utf-8"))


def load_reference(pass_dir):
    tracks = []
    parsed = []
    d = btc.parse(os.path.join(pass_dir, "main.md"))
    parsed.append(("main", "main", d))
    sd = os.path.join(pass_dir, "subagents")
    if os.path.isdir(sd):
        for f in sorted(os.listdir(sd)):
            if f.startswith("subagent_") and f.endswith(".md"):
                parsed.append((f[:-3], "subagent", btc.parse(os.path.join(sd, f))))
    t0 = datetime.fromisoformat(parsed[0][2]["calls"][0]["ts"])
    for tid, kind, d in parsed:
        say = {c["n"]: " ".join(c["text"].split())[:700] for c in d["calls"]}
        tools = []
        for seq, tc in enumerate(d["tools"], 1):
            try:
                args = json.loads(tc["args"]) if tc["args"] else {}
            except Exception:
                args = {}
            blocks = d["res"].get(tc["kid"], [])
            tools.append({"seq": seq, "name": tc["name"], "args": args,
                          "t": (datetime.fromisoformat(tc["ts"]) - t0).total_seconds(),
                          "say": say.get(tc["call"], ""),
                          "err": len(blocks) >= 2 and '"is_error": true' in blocks[1]})
        tracks.append({"id": tid, "kind": kind, "tools": tools, "final_text": "",
                       "model_calls": [{"n": c["n"], "text": " ".join(c["text"].split())[:700]} for c in d["calls"]]})
    fa = os.path.join(pass_dir, "final_answer.md")
    for tr in tracks:
        if tr["kind"] == "main" and os.path.isfile(fa):
            tr["final_text"] = open(fa, encoding="utf-8", errors="replace").read()
    meta = {}
    mp = os.path.join(pass_dir, "metadata.json")
    if os.path.isfile(mp):
        meta = json.load(open(mp, encoding="utf-8"))
    tok = meta.get("tokens") or {}
    return {"tracks": tracks,
            "reasoning_per_call": (tok.get("reasoning") or 0) / float(tok.get("model_calls") or 1),
            "calls": tok.get("model_calls") or 0}


# ---------------------------------------------------------------- metrics
def lcs_len(a, b):
    prev = [0] * (len(b) + 1)
    for x in a:
        cur = [0]
        for j, y in enumerate(b):
            cur.append(prev[j] + 1 if x == y else max(prev[j + 1], cur[j]))
        prev = cur
    return prev[-1]


def seq_sim(a, b):
    if not a and not b:
        return 1.0
    return 2.0 * lcs_len(a, b) / (len(a) + len(b))


def cosine(ca, cb):
    keys = set(ca) | set(cb)
    dot = sum(ca[k] * cb[k] for k in keys)
    na = math.sqrt(sum(v * v for v in ca.values()))
    nb = math.sqrt(sum(v * v for v in cb.values()))
    return dot / (na * nb) if na and nb else 0.0


def phases(labels):
    def tag(x):
        if x.startswith("Task"):
            return "TASK"
        if x == "Agent":
            return "SPAWN"
        if x == "Bash":
            return "SHELL"
        if x in WEB:
            return "WEB"
        return "FILE"
    out = []
    for x in labels:
        t = tag(x)
        if not out or out[-1] != t:
            out.append(t)
    return out


def checklist(L, has_solution):
    def first(x):
        for i, v in enumerate(L):
            if v == x:
                return i
        return None
    n_lead = 0
    for v in L:
        if v == "TaskCreate":
            n_lead += 1
        else:
            break
    a = first("Agent")
    b = first("Bash")
    w = first("Write")
    last_a = max([i for i, v in enumerate(L) if v == "Agent"], default=None)
    after_b = L[b:] if b is not None else []
    agents_before_bash = sum(1 for v in L[:b] if v == "Agent") if b is not None else sum(1 for v in L if v == "Agent")
    return {
        "opens with a burst of TaskCreate (>=2)": n_lead >= 2,
        "marks a task in_progress before spawning": a is not None and first("TaskUpdate.in_progress") is not None and first("TaskUpdate.in_progress") < a,
        "spawns >=2 subagents before the first Bash": a is not None and (b is None or a < b) and agents_before_bash >= 2,
        "runs Bash after the subagents": a is not None and b is not None and b > a,
        "checks sources with web tools after that Bash": any(v in WEB for v in after_b),
        "spawns an auditor after the first Bash": b is not None and last_a is not None and last_a > b,
        "searches for citations after the last Agent": last_a is not None and any(v in WEB for v in L[last_a + 1:]),
        "writes the proof late, after the last Agent": w is not None and (last_a is None or w > last_a) and w >= 0.5 * (len(L) - 1),
        "finishes by marking tasks completed": bool(L) and L[-1] == "TaskUpdate.completed",
        "produces a complete solution": has_solution,
    }


def score(ref, cand, proof_ok):
    rm = [x for x in ref["tracks"] if x["kind"] == "main"][0]
    cm = [x for x in cand["tracks"] if x["kind"] == "main"][0]
    RL = [label(t) for t in rm["tools"]]
    CL = [label(t) for t in cm["tools"]]

    def all_tools(run, kind=None):
        return [t for tr in run["tracks"] if kind is None or tr["kind"] == kind for t in tr["tools"]]

    def counts(run, kind=None):
        return Counter(canon(t["name"]) for t in all_tools(run, kind))

    comp = {}
    comp["seq"] = seq_sim(RL, CL)
    comp["phase"] = seq_sim(phases(RL), phases(CL))
    ref_ok = len(rm["final_text"]) > 1500
    chk = checklist(CL, proof_ok)
    comp["struct"] = sum(chk.values()) / len(chk)
    comp["dist"] = (cosine(counts(ref), counts(cand)) + cosine(counts(ref, "main"), counts(cand, "main"))
                    + cosine(counts(ref, "subagent"), counts(cand, "subagent"))) / 3.0
    n_ref = sum(1 for v in RL if v == "Agent")
    n_c = sum(1 for v in CL if v == "Agent")
    comp["spawn"] = max(0.0, 1.0 - abs(n_c - n_ref) / float(n_ref or 1))

    def web_frac(run):
        sub = all_tools(run, "subagent")
        if not sub:
            return None
        return sum(1 for t in sub if canon(t["name"]) in WEB) / float(len(sub))
    rw, cw = web_frac(ref), web_frac(cand)
    comp["sub_mix"] = 0.0 if cw is None else max(0.0, 1.0 - abs(cw - rw))

    def narr(tr):
        calls = tr["model_calls"]
        with_text = sum(1 for c in calls if c.get("text"))
        return with_text / float(len(calls)) if calls else 0.0
    comp["narration"] = max(0.0, 1.0 - abs(narr(cm) - narr(rm)))

    def wait_frac(tr):
        ts = [t["t"] for t in tr["tools"]]
        if len(ts) < 2 or ts[-1] <= ts[0]:
            return 0.0
        gaps = [b - a for a, b in zip(ts, ts[1:]) if b - a > 240]
        return sum(gaps) / (ts[-1] - ts[0])
    comp["wait"] = max(0.0, 1.0 - abs(wait_frac(cm) - wait_frac(rm)))

    def par(tr):
        return len(tr["tools"]) / float(len(tr["model_calls"])) if tr["model_calls"] else 0.0
    rp, cp = par(rm), par(cm)
    comp["parallel"] = max(0.0, 1.0 - abs(math.log(cp / rp))) if cp and rp else 0.0

    # how much the model reasons per model call, compared with the reference (tokens)
    def rpc(run):
        calls = [c for tr in run["tracks"] for c in tr["model_calls"]]
        rt = sum(c.get("reasoning_tokens") or 0 for c in calls)
        return (rt / len(calls)) if calls else 0.0
    rr, rc = ref.get("reasoning_per_call") or 0.0, rpc(cand)
    ratio = (rc / rr) if (rr and rc) else 0.0
    comp["thinking"] = min(ratio, 1.0 / ratio) if ratio else (1.0 if not rr else 0.0)
    comp["thinking_ratio"] = ratio

    extra = {k: comp[k] for k in ("wait", "parallel")}
    overall = sum(WEIGHTS[k] * comp[k] for k in WEIGHTS)
    return {"overall": round(overall, 4), "components": {k: round(v, 3) for k, v in comp.items()},
            "weights": WEIGHTS, "extra": {k: round(v, 3) for k, v in extra.items()},
            "reasoning_per_call": {"ref": round(rr), "cand": round(rc)},
            "checklist": chk, "ref_main": RL, "cand_main": CL,
            "counts": {"ref": dict(counts(ref)), "cand": dict(counts(cand))},
             "sizes": {"ref_tools": len(all_tools(ref)), "cand_tools": len(all_tools(cand)),
                       "ref_subagents": len(ref["tracks"]) - 1, "cand_subagents": len(cand["tracks"]) - 1}}


def short(L):
    out = []
    for v in L:
        out.append({"TaskUpdate.in_progress": "TaskUpdate(in_progress)", "TaskUpdate.completed": "TaskUpdate(completed)"}.get(v, v))
    return out


def report(run_dir, ref_dir, append=True):
    cand = load_candidate(run_dir)
    ref = load_reference(ref_dir)
    proof = os.path.join(run_dir, "workspace", "proof.md")
    proof_ok = os.path.isfile(proof) and os.path.getsize(proof) > 1500
    r = score(ref, cand, proof_ok)
    meta = {}
    mp = os.path.join(run_dir, "metadata.json")
    if os.path.isfile(mp):
        meta = json.load(open(mp, encoding="utf-8"))
    r["variant"] = meta.get("variant", "?")
    r["status"] = meta.get("status", "?")
    json.dump(r, open(os.path.join(run_dir, "score.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("=" * 72)
    print("overall similarity to Hy4 %s: %.3f   (variant %s, status %s)" % (
        os.path.basename(os.path.normpath(ref_dir)), r["overall"], r["variant"], r["status"]))
    print("  " + "  ".join("%s=%.2f" % (k, v) for k, v in r["components"].items() if not k.endswith("_ratio")))
    print("  reasoning tokens per model call: ref %d, cand %d (%.2fx)" % (
        r["reasoning_per_call"]["ref"], r["reasoning_per_call"]["cand"], r["components"]["thinking_ratio"]))
    print("  sizes:", r["sizes"])
    print("  structural checklist:")
    for k, v in r["checklist"].items():
        print("    [%s] %s" % ("x" if v else " ", k))
    print("  tool counts  ref :", dict(sorted(r["counts"]["ref"].items(), key=lambda x: -x[1])))
    print("  tool counts  cand:", dict(sorted(r["counts"]["cand"].items(), key=lambda x: -x[1])))
    print("  ref  main chain:", " → ".join(short(r["ref_main"])))
    print("  cand main chain:", " → ".join(short(r["cand_main"])))
    if append:
        path = os.path.join(ROOT, "scores.tsv")
        cols = (["variant", "run", "overall"] + list(WEIGHTS)
                + ["status", "library", "minutes", "cand_tools", "cand_subagents"])
        head = "\t".join(cols) + "\n"
        old = open(path, encoding="utf-8").read() if os.path.exists(path) else ""
        if old and not old.startswith(head):
            old = ""                      # rows written under an older column set are not comparable
        with open(path, "w", encoding="utf-8") as f:
            f.write(old or head)
            f.write("%s\t%s\t%.4f\t%s\t%s\t%d\t%.0f\t%d\t%d\n" % (
                r["variant"], os.path.basename(os.path.normpath(run_dir)), r["overall"],
                "\t".join("%.3f" % r["components"][k] for k in WEIGHTS), r["status"],
                (meta.get("library") or {}).get("papers", 0), (meta.get("duration_seconds") or 0) / 60.0,
                r["sizes"]["cand_tools"], r["sizes"]["cand_subagents"]))
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir")
    ap.add_argument("--ref", default=os.path.join(DATASET, "HYM001", "pass_01"))
    ap.add_argument("--no-append", action="store_true")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    report(a.run_dir, a.ref, append=not a.no_append)


if __name__ == "__main__":
    main()

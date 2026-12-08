# -*- coding: utf-8 -*-
"""Convert a Claude Code session JSONL (plus its subagent JSONLs) into the trajectory.json
shape that compare.py reads.

    python cc_to_trajectory.py --session runs/HYM001/<session>.jsonl --out runs/HYM001 --problem HYM001

Claude Code writes:
  <session>.jsonl                       main conversation
  <session>/subagents/agent-<id>.jsonl  one file per subagent
  <session>/subagents/agent-<id>.meta.json  {agentType, description, toolUseId, model, ...}

The transcript splits one API response into several `assistant` entries that share `message.id`
(one block each: thinking, text, tool_use).  They are grouped back into one model call here, or
the tool count and token counts would be multiplied.
"""
import argparse
import glob
import json
import os
import sys
from datetime import datetime

sys.stdout.reconfigure(encoding="utf-8")


def ts_of(row):
    s = row.get("timestamp") or ""
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def text_of(content):
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    out = []
    for b in content:
        if isinstance(b, str):
            out.append(b)
        elif isinstance(b, dict):
            if b.get("type") == "text":
                out.append(b.get("text") or "")
            elif b.get("type") == "tool_result":
                out.append(text_of(b.get("content")))
    return "\n".join(x for x in out if x)


def read_rows(path):
    rows = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            if isinstance(d, dict):
                rows.append(d)
    return rows


def parse_track(path, track_id, kind, label, parent=None):
    rows = read_rows(path)
    stamps = [s for s in (ts_of(r) for r in rows) if s]
    t0 = min(stamps) if stamps else 0.0

    # The first user message is the prompt (subagents) or the task (main).
    prompt = ""
    for r in rows:
        if r.get("type") == "user" and isinstance(r.get("message"), dict):
            c = r["message"].get("content")
            t = text_of(c)
            if t.strip():
                prompt = t
                break

    # Group the assistant entries by message.id; each group is one model call.
    groups = {}
    order = []
    for r in rows:
        if r.get("type") != "assistant" or not isinstance(r.get("message"), dict):
            continue
        m = r["message"]
        mid = m.get("id") or r.get("uuid")
        g = groups.get(mid)
        if g is None:
            g = {"id": mid, "stamp": ts_of(r) or t0, "blocks": [], "usage": m.get("usage") or {},
                 "model": m.get("model"), "stop": m.get("stop_reason")}
            groups[mid] = g
            order.append(g)
        for b in m.get("content") or []:
            if isinstance(b, dict):
                g["blocks"].append(b)

    # Tool calls, in model-call order.
    tool_by_id = {}
    tools = []
    calls = []
    for n, g in enumerate(order, 1):
        text = "\n".join(b.get("text") or "" for b in g["blocks"] if b.get("type") == "text").strip()
        think = "\n".join(b.get("thinking") or "" for b in g["blocks"] if b.get("type") == "thinking").strip()
        tool_ids = []
        for b in g["blocks"]:
            if b.get("type") != "tool_use":
                continue
            tid = b.get("id") or ""
            tool_ids.append(tid)
            t = {"id": tid, "track": track_id, "call": n, "name": b.get("name") or "",
                 "args": b.get("input") if isinstance(b.get("input"), dict) else {},
                 "row": len(tools), "t": round(g["stamp"] - t0, 3), "result": "",
                 "error": False, "dur": 0.0, "say": text[:700], "seq": len(tools) + 1}
            tools.append(t)
            tool_by_id[tid] = t
        u = g["usage"] or {}
        calls.append({"n": n, "t": round(g["stamp"] - t0, 3), "dur": 0.0,
                      "finish": "tool_calls" if tool_ids else "stop",
                      "text": text, "reasoning": think,
                      "prompt_tokens": u.get("input_tokens") or 0,
                      "completion_tokens": u.get("output_tokens") or 0,
                      "reasoning_tokens": (u.get("output_tokens_details") or {}).get("thinking_tokens") or 0,
                      "cached_tokens": u.get("cache_read_input_tokens") or 0,
                      "tool_ids": tool_ids, "model": g.get("model")})

    # Tool results and Agent metadata.
    agent_meta = {}
    for r in rows:
        if r.get("type") != "user":
            continue
        tur = r.get("toolUseResult")
        if isinstance(tur, dict) and tur.get("agentId"):
            agent_meta[tur["agentId"]] = tur
        m = r.get("message")
        if not isinstance(m, dict):
            continue
        c = m.get("content")
        if not isinstance(c, list):
            continue
        for b in c:
            if not isinstance(b, dict) or b.get("type") != "tool_result":
                continue
            t = tool_by_id.get(b.get("tool_use_id"))
            if not t:
                continue
            t["result"] = text_of(b.get("content"))[:6000]
            t["error"] = bool(b.get("is_error"))
            st = ts_of(r)
            if st:
                t["dur"] = round(max(0.0, st - (t0 + t["t"])), 3)

    # Durations: until the next model call or the last timestamp.
    for i, c in enumerate(calls):
        nxt = calls[i + 1]["t"] if i + 1 < len(calls) else round((max(stamps) if stamps else t0) - t0, 3)
        c["dur"] = round(max(0.0, nxt - c["t"]), 3)

    final = ""
    for c in reversed(calls):
        if c["text"].strip():
            final = c["text"]
            break
    end = round((max(stamps) if stamps else t0) - t0, 3)
    return {"id": track_id, "kind": kind, "label": label, "parent": parent, "title": "",
            "prompt": prompt, "extra": {"models": sorted({c.get("model") for c in calls if c.get("model")})},
            "start": 0.0, "end": end, "status": "ok", "final_text": final,
            "model_calls": calls, "tools": tools, "agent_meta": agent_meta}


def session_files(session_path):
    stem = os.path.splitext(os.path.basename(session_path))[0]
    d = os.path.join(os.path.dirname(session_path), stem, "subagents")
    return sorted(glob.glob(os.path.join(d, "agent-*.jsonl")))


def convert(session_path, out_dir, problem_id):
    os.makedirs(out_dir, exist_ok=True)
    main = parse_track(session_path, "main", "main", "主智能体")
    main["parent"] = None

    subs = []
    for f in session_files(session_path):
        agent_id = os.path.basename(f)[len("agent-"):-len(".jsonl")]
        meta = {}
        mp = f[:-len(".jsonl")] + ".meta.json"
        if os.path.isfile(mp):
            try:
                meta = json.load(open(mp, encoding="utf-8"))
            except Exception:
                meta = {}
        tr = parse_track(f, "subagent", "subagent", meta.get("description") or "subagent")
        tr["parent"] = "main"
        tr["extra"].update({"agent_id": agent_id, "agent_type": meta.get("agentType"),
                            "requested_model": meta.get("model"),
                            "tool_use_id": meta.get("toolUseId"),
                            "description": meta.get("description")})
        subs.append(tr)
    subs.sort(key=lambda t: t["start"])
    for i, tr in enumerate(subs, 1):
        tr["id"] = "subagent_%03d" % i
        for t in tr["tools"]:
            t["track"] = tr["id"]

    tracks = [main] + subs
    t0 = min((t["start"] for t in tracks), default=0.0)
    duration = max((t["end"] for t in tracks), default=0.0)
    traj = {"t0": "", "duration": duration, "tracks": tracks}
    with open(os.path.join(out_dir, "trajectory.json"), "w", encoding="utf-8") as f:
        json.dump(traj, f, ensure_ascii=False, indent=1)

    # A system-prompt snapshot, when Claude Code recorded one, is useful for the fidelity audit.
    for r in read_rows(session_path):
        a = r.get("attachment") or {}
        if a.get("type") == "prompt_snapshot":
            sp = "\n".join(a.get("systemPrompt") or [])
            if sp:
                open(os.path.join(out_dir, "system_prompt.md"), "w", encoding="utf-8").write(sp)
            break

    final = main["final_text"]
    if final:
        open(os.path.join(out_dir, "final_response.md"), "w", encoding="utf-8").write(final)
    proof = os.path.join(out_dir, "workspace", "proof.md")
    if os.path.isfile(proof):
        import shutil
        shutil.copy(proof, os.path.join(out_dir, "final_answer.md"))

    tokens = {"prompt": 0, "completion": 0, "reasoning": 0}
    for tr in tracks:
        for c in tr["model_calls"]:
            tokens["prompt"] += c.get("prompt_tokens") or 0
            tokens["completion"] += c.get("completion_tokens") or 0
            tokens["reasoning"] += c.get("reasoning_tokens") or 0
    meta = {"variant": "claude-code", "problem_id": problem_id, "model": main["extra"]["models"],
            "status": "ok", "submitted_answer": os.path.isfile(proof),
            "duration_seconds": round(duration, 1),
            "model_calls": sum(len(t["model_calls"]) for t in tracks),
            "tool_calls": sum(len(t["tools"]) for t in tracks),
            "subagents": len(subs), "tokens": tokens}
    with open(os.path.join(out_dir, "metadata.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
    return meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--session", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--problem", default="HYM001")
    a = ap.parse_args()
    m = convert(os.path.abspath(a.session), os.path.abspath(a.out), a.problem)
    print("converted:", json.dumps(m, ensure_ascii=False))


if __name__ == "__main__":
    main()

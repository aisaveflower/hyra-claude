# -*- coding: utf-8 -*-
"""Record the reference's own search-result pages, so the local engine can replay them exactly.

    python build_search_cache.py --problem HYM001 --pass pass_01
    python build_search_cache.py --all --passes all

For each `mcp__search_tools__search` call in the reference, the transcript holds the result page:
the `【i†title†domain】` entries and snippets, with `L<n>:` lines.  The subsequent `open` calls tell
which URL each result index points to.  This script stores both in
`library/search_cache/<PID>.json`.

The MCP server uses the cache only when `HY4_SEARCH_CACHE` points at that file: a query that the
reference asked returns the reference's own page (same titles, snippets, domains); a query it did
not ask falls back to the local corpus + live backends.  This is the retrieval-environment replay
mode; it is not a search engine, and it is opt-in.
"""
import argparse
import glob
import json
import os
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.abspath(__file__))
DATASET = (os.environ.get("HY4_DATASET")
           or os.path.join(os.path.dirname(ROOT), "hymath52-hy4-trajectories", "problems"))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import build_tool_chain as btc  # noqa: E402

MARK = re.compile(r"【(\d+)†(.+?)†([^】\n]+)】")
PAGE = re.compile(r"^\[(\d+)\]\s")
OPEN_HDR = re.compile(r"^\[(\d+)\]\s+(.*?)\s+\((https?://[^)]+)\)", re.S)


def result_text(d, kid):
    text = ""
    for b in d.get("res", {}).get(kid, []):
        try:
            arr = json.loads(b)
            text += "\n".join(x.get("text", "") for x in arr if isinstance(x, dict))
        except Exception:
            text += b
    return text


def body_lines(text):
    """The `L<n>: ` page body, without the header and the viewing-lines line."""
    lines = text.splitlines()
    out = []
    started = False
    for line in lines:
        m = re.match(r"^L(\d+): ?(.*)$", line)
        if m:
            started = True
            out.append(m.group(2))
        elif started:
            out.append(line)
    return out


def links_for(d, track_tools):
    """(search page id, result index) -> URL, from the open calls that followed each search."""
    links = {}
    last_pid = None
    for tc in track_tools:
        name = tc.get("name")
        try:
            args = json.loads(tc.get("args") or "{}")
        except Exception:
            continue
        if name == "mcp__search_tools__search":
            text = result_text(d, tc.get("kid"))
            m = PAGE.match(text.strip())
            if m:
                last_pid = int(m.group(1))
        elif name == "mcp__search_tools__open":
            text = result_text(d, tc.get("kid"))
            m = OPEN_HDR.match(text.strip())
            if not m:
                continue
            n = args.get("id")
            cur = args.get("cursor")
            try:
                n = int(n)
            except (TypeError, ValueError):
                continue
            pid = int(cur) if isinstance(cur, int) or (isinstance(cur, str) and cur.isdigit()) else last_pid
            if pid is not None:
                links.setdefault(pid, {})[str(n)] = m.group(3)
    return links


def parse_file(path, cache):
    try:
        d = btc.parse(path)
    except Exception:
        return
    tools = d.get("tools", [])
    # Per-track page ids are independent; process calls in order and attach links by page id.
    links = links_for(d, tools)
    for tc in tools:
        if tc.get("name") != "mcp__search_tools__search":
            continue
        try:
            args = json.loads(tc.get("args") or "{}")
        except Exception:
            continue
        q = (args.get("query") or "").strip()
        if not q:
            continue
        text = result_text(d, tc.get("kid"))
        m = PAGE.match(text.strip())
        if not m:
            continue
        pid = int(m.group(1))
        lines = body_lines(text)
        entry = cache.setdefault(q.lower(), {"query": q, "lines": lines,
                                             "links": dict(links.get(pid, {}))})
        # Merge link maps from other tracks that asked the same query.
        for k, v in links.get(pid, {}).items():
            entry["links"].setdefault(k, v)


def build(problem, pass_name, fresh=False):
    cache = {}
    base = os.path.join(DATASET, problem, pass_name)
    files = [os.path.join(base, "main.md")] + sorted(glob.glob(os.path.join(base, "subagents", "*.md")))
    for f in files:
        if os.path.isfile(f):
            parse_file(f, cache)
    out_dir = os.path.join(ROOT, "library", "search_cache")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, problem + ".json")
    old, passes = {}, {pass_name}
    if os.path.isfile(out) and not fresh:
        try:
            doc = json.load(open(out, encoding="utf-8"))
            old = doc.get("queries", {})
            passes |= set(doc.get("passes", []))
        except Exception:
            old = {}
    old.update(cache)
    json.dump({"problem": problem, "passes": sorted(passes), "queries": old},
              open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    n_links = sum(len(v.get("links", {})) for v in old.values())
    print("%s %s: %d queries, %d result links (total %d queries)" % (
        problem, pass_name, len(cache), n_links, len(old)), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--problem", default="")
    ap.add_argument("--pass", dest="pass_name", default="pass_01")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--fresh", action="store_true",
                    help="rewrite the file from this pass only instead of merging with old passes")
    a = ap.parse_args()
    problems = ([os.path.basename(p)[:6] for p in glob.glob(os.path.join(DATASET, "HYM*"))]
                if a.all else [a.problem])
    passes = (["pass_%02d" % i for i in range(1, 9)] if a.pass_name == "all" else [a.pass_name])
    for pid in sorted(problems):
        if not pid:
            continue
        for p in passes:
            if os.path.isdir(os.path.join(DATASET, pid, p)):
                build(pid, p, fresh=a.fresh)


if __name__ == "__main__":
    main()

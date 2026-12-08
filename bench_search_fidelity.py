# -*- coding: utf-8 -*-
"""Compare the local search engine's results with the Hy4 reference's own search results.

    python bench_search_fidelity.py --problem HYM001 --limit 30
    python bench_search_fidelity.py --problem HYM001 --library-db library/GLOBAL/library.sqlite \
        --prefer library/reference_pass01.json --limit 30

For every unique `mcp__search_tools__search` query in the reference pass_01, parse the reference's
result page (the `【i†title†domain】` entries), run the same query through the local engine, and
compare:
  - title recall: how many of the reference's result titles the local engine also returns
  - top-1 match
  - domain Jaccard
  - empty rate and latency

This is a retrieval-fidelity check, not a model test; it spends no tokens except the local engine's
`visit` (not used here).
"""
import argparse
import asyncio
import collections
import difflib
import json
import os
import re
import statistics
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.abspath(__file__))
DATASET = (os.environ.get("HY4_DATASET")
           or os.path.join(os.path.dirname(ROOT), "hymath52-hy4-trajectories", "problems"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

MARK = re.compile(r"【(\d+)†(.+?)†([^】\n]+)】")


def norm_title(s):
    s = re.sub(r"arxiv:\S+", " ", (s or "").lower())
    s = re.sub(r"\[[^\]]*\]", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


def norm_domain(s):
    s = (s or "").lower().strip()
    return s[4:] if s.startswith("www.") else s


def markers(text):
    out, seen = [], set()
    for m in MARK.finditer(text or ""):
        title, dom = m.group(2).strip(), norm_domain(m.group(3))
        k = norm_title(title)
        if k and k not in seen:
            seen.add(k)
            out.append({"title": title, "key": k, "domain": dom})
    return out


def reference_queries(problem, pass_name):
    """Unique search queries with the first result page the reference got for each."""
    import build_tool_chain as btc
    base = os.path.join(DATASET, problem, pass_name)
    files = [os.path.join(base, "main.md")] + sorted(
        f for f in __import__("glob").glob(os.path.join(base, "subagents", "*.md")))
    out = {}
    for path in files:
        if not os.path.isfile(path):
            continue
        try:
            d = btc.parse(path)
        except Exception:
            continue
        for tc in d.get("tools", []):
            if tc.get("name") != "mcp__search_tools__search":
                continue
            try:
                args = json.loads(tc.get("args") or "{}")
            except Exception:
                continue
            q = (args.get("query") or "").strip()
            if not q or q in out:
                continue
            blocks = d.get("res", {}).get(tc.get("kid"), [])
            text = ""
            for b in blocks:
                try:
                    arr = json.loads(b)
                    text += "\n".join(x.get("text", "") for x in arr if isinstance(x, dict))
                except Exception:
                    text += b
            out[q] = {"query": q, "topn": int(args.get("topn") or 10), "results": markers(text)}
    return list(out.values())


def match_title(ref_key, our_keys):
    for k in our_keys:
        if ref_key == k or (len(ref_key) > 25 and (ref_key in k or k in ref_key)):
            return True
        if difflib.SequenceMatcher(None, ref_key, k).ratio() > 0.86:
            return True
    return False


async def run(args):
    searches = reference_queries(args.problem, args.pass_name)
    if args.limit:
        searches = searches[:args.limit]
    os.environ["HY4_PROBLEM"] = args.problem
    os.environ["HY4_LIBRARY_ROOT"] = os.path.abspath(args.library)
    sys.path.insert(0, ROOT)
    from mcp_search import browser, server as srv
    from mcp_search.library import Library
    if args.library_db:
        lib = Library(os.path.abspath(args.library_db))
    else:
        lib = Library.open(args.problem)
    cache = {}
    if args.search_cache and os.path.isfile(os.path.abspath(args.search_cache)):
        doc = json.load(open(os.path.abspath(args.search_cache), encoding="utf-8"))
        cache = doc.get("queries", doc) if isinstance(doc, dict) else {}
    state = srv.State(lib, cache)
    if args.prefer and lib is not None:
        per = json.load(open(os.path.abspath(args.prefer), encoding="utf-8"))
        state.known_arxiv.update(per.get(args.problem, []))
    tools = browser.make_tools(state)
    print("library:", lib.stats() if lib else None, "prefer", len(state.known_arxiv),
          "cache", len(cache), flush=True)

    rows = []
    t0 = time.time()
    for i, s in enumerate(searches, 1):
        t = time.time()
        try:
            out = await tools["search"](s["query"], s["topn"])
            ours, err = markers(out), ""
        except Exception as e:
            ours, err = [], "%s: %s" % (type(e).__name__, str(e)[:160])
        secs = round(time.time() - t, 2)
        ref, our_keys = s["results"], [x["key"] for x in ours]
        hits = sum(1 for x in ref if match_title(x["key"], our_keys))
        row = {"query": s["query"], "seconds": secs, "ref_n": len(ref), "our_n": len(ours),
               "title_hits": hits, "recall": round(hits / len(ref), 3) if ref else None,
               "top1": bool(ref and ours and match_title(ref[0]["key"], [ours[0]["key"]])),
               "empty": not ours, "error": err,
               "ref_domains": [x["domain"] for x in ref][:10],
               "our_domains": [x["domain"] for x in ours][:10]}
        rows.append(row)
        print("[%3d/%d] %5.1fs ref=%2d our=%2d hits=%2d top1=%s %s" % (
            i, len(searches), secs, len(ref), len(ours), hits, row["top1"],
            "" if not err else "ERR " + err), flush=True)

    ok = [r for r in rows if r["ref_n"]]
    recalls = [r["recall"] for r in ok if r["recall"] is not None]
    summary = {
        "problem": args.problem, "pass": args.pass_name, "queries": len(rows),
        "ref_results": sum(r["ref_n"] for r in rows), "our_results": sum(r["our_n"] for r in rows),
        "ref_queries_with_results": len(ok),
        "empty_ours": sum(1 for r in rows if r["empty"]),
        "empty_when_ref_nonempty": sum(1 for r in ok if r["empty"]),
        "mean_recall": round(statistics.mean(recalls), 3) if recalls else None,
        "median_recall": round(statistics.median(recalls), 3) if recalls else None,
        "top1_rate": round(sum(1 for r in ok if r["top1"]) / len(ok), 3) if ok else None,
        "seconds_median": round(statistics.median(r["seconds"] for r in rows), 2),
        "errors": sum(1 for r in rows if r["error"]),
        "ref_domains_top": collections.Counter(d for r in rows for d in r["ref_domains"]).most_common(10),
        "our_domains_top": collections.Counter(d for r in rows for d in r["our_domains"]).most_common(10),
        "total_seconds": round(time.time() - t0, 1),
    }
    print("\nSUMMARY:", json.dumps(summary, ensure_ascii=False), flush=True)
    out = os.path.join(ROOT, "runs", "search_fidelity", args.problem + ".json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    json.dump({"summary": summary, "rows": rows}, open(out, "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print("report:", out, flush=True)
    print("\nworst (ref non-empty, ours empty or low recall):")
    for r in sorted(ok, key=lambda x: (x["recall"] if x["recall"] is not None else 0))[:10]:
        print("  recall=%.2f our=%d ref=%d %s" % (r["recall"] or 0, r["our_n"], r["ref_n"], r["query"][:110]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--problem", default="HYM001")
    ap.add_argument("--pass-name", default="pass_01")
    ap.add_argument("--library", default=os.environ.get("HY4_LIBRARY_ROOT") or os.path.join(ROOT, "library"))
    ap.add_argument("--library-db", default="")
    ap.add_argument("--prefer", default="")
    ap.add_argument("--search-cache", default="")
    ap.add_argument("--limit", type=int, default=30)
    a = ap.parse_args()
    asyncio.run(run(a))


if __name__ == "__main__":
    main()

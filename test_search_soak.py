# -*- coding: utf-8 -*-
"""Independent soak test for the search_tools engine.

It replays the search queries the Hy4 reference used on one problem (plus a few open/find/visit
calls) directly against the Python tools, then repeats a shorter sequence through the real MCP
stdio server.  Nothing here touches Claude Code or the model API except the `visit` extraction.

    python test_search_soak.py --problem HYM001 --searches 40 --open-every 3 --visits 5
    python test_search_soak.py --problem HYM001 --mcp-only --mcp-calls 20

The point is to see, before spending model budget on full problems:
  - does search/open/find/visit keep working over a long sequence (no crash, no hang)?
  - how much of it is answered by the local arXiv library, and how much needs the live backends?
  - how long a search takes, and which queries fail?
"""
import argparse
import asyncio
import glob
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
DEFAULT_LIBRARY = os.environ.get("HY4_LIBRARY_ROOT") or os.path.join(ROOT, "library")


def reference_ops(problem, pass_name="pass_01"):
    """The unique search queries and visit URLs the reference used on this pass."""
    base = os.path.join(DATASET, problem, pass_name)
    searches, visits, files = [], [], []
    for f in [os.path.join(base, "main.md")] + sorted(glob.glob(os.path.join(base, "subagents", "*.md"))):
        if not os.path.isfile(f):
            continue
        files.append(f)
        t = open(f, encoding="utf-8", errors="replace").read()
        for m in re.finditer(r"^\*\*Tool Call: `(mcp__search_tools__[a-z]+)`\*\*[^\n]*\n\n```json\n(.*?)\n```",
                             t, re.S | re.M):
            name = m.group(1).split("__")[-1]
            try:
                a = json.loads(m.group(2))
            except Exception:
                continue
            if name == "search" and a.get("query"):
                searches.append((a["query"], int(a.get("topn") or 10)))
            elif name == "visit" and a.get("url"):
                visits.append((a["url"], a.get("goal") or ""))
    def uniq(items):
        out, seen = [], set()
        for x in items:
            k = json.dumps(x, sort_keys=True, ensure_ascii=False)
            if k not in seen:
                seen.add(k)
                out.append(x)
        return out
    return uniq(searches), uniq(visits), files


def page_id(out):
    m = re.match(r"\[(\d+)\]", out or "")
    return int(m.group(1)) if m else None


def n_results(out):
    return (out or "").count("  * \u3010")


def longest_word(q):
    words = re.findall(r"[A-Za-z][A-Za-z\-]{3,}", q)
    return max(words, key=len) if words else ""


def stats(rows, key):
    vals = [r[key] for r in rows if r.get(key) is not None]
    if not vals:
        return {}
    vals.sort()
    return {"n": len(vals), "median": round(statistics.median(vals), 2),
            "p90": round(vals[min(len(vals) - 1, int(len(vals) * 0.9))], 2),
            "max": round(max(vals), 2), "sum": round(sum(vals), 1)}


async def direct(args, searches, visits):
    os.environ["HY4_PROBLEM"] = args.problem
    os.environ["HY4_LIBRARY_ROOT"] = os.path.abspath(args.library)
    sys.path.insert(0, ROOT)
    from mcp_search import browser, server as srv
    from mcp_search.library import Library
    if args.library_db:
        lib = Library(os.path.abspath(args.library_db))
    else:
        lib = Library.open(args.problem)
    state = srv.State(lib)
    if args.prefer and lib is not None:
        per = json.load(open(os.path.abspath(args.prefer), encoding="utf-8"))
        state.known_arxiv.update(per.get(args.problem, []))
    tools = browser.make_tools(state)
    print("library:", lib.stats() if lib else None, "prefer", len(state.known_arxiv), flush=True)

    rep = {"library": lib.stats() if lib else None, "search": [], "open": [], "find": [], "visit": []}
    todo = searches[:args.searches]
    t_all = time.time()
    for i, (q, topn) in enumerate(todo, 1):
        r = {"query": q}
        lib_hits = browser._library_hits(state, q)
        r["library_hits"] = len(lib_hits)
        t = time.time()
        try:
            out = await tools["search"](q, topn)
            r["seconds"] = round(time.time() - t, 2)
            r["results"] = n_results(out)
            r["pid"] = page_id(out)
            r["chars"] = len(out)
            r["empty"] = r["results"] == 0
            if r["results"] and r["pid"] and (i % max(1, args.open_every) == 0):
                t2 = time.time()
                try:
                    opened = await tools["open"](0, r["pid"], 0, args.open_lines)
                    r["open"] = {"seconds": round(time.time() - t2, 2), "pid": page_id(opened),
                                 "chars": len(opened), "error": "Failed" in opened[:200] or "Error:" in opened[:200]}
                    if r["open"]["pid"] and not r["open"]["error"]:
                        term = longest_word(q)
                        if term:
                            t3 = time.time()
                            found = await tools["find"](term, r["open"]["pid"])
                            r["find"] = {"seconds": round(time.time() - t3, 2), "matches": found.count("match at L"),
                                         "empty": "No `find` results" in found}
                except Exception as e:
                    r["open"] = {"error": "%s: %s" % (type(e).__name__, str(e)[:160])}
        except Exception as e:
            r["seconds"] = round(time.time() - t, 2)
            r["error"] = "%s: %s" % (type(e).__name__, str(e)[:200])
        rep["search"].append(r)
        print("[%3d/%d] %5.1fs lib=%d res=%s %s%s" % (
            i, len(todo), r.get("seconds", 0), r["library_hits"], r.get("results"),
            "" if not r.get("error") else "ERR " + r["error"],
            "" if "open" not in r else (" open=%ss find=%s" % (r["open"].get("seconds"), r["find"].get("matches")) if "find" in r else " open ERR")), flush=True)

    for i, (url, goal) in enumerate(visits[:args.visits], 1):
        t = time.time()
        try:
            out = await tools["visit"](url, goal)
            rep["visit"].append({"url": url, "seconds": round(time.time() - t, 2), "chars": len(out),
                                 "error": "Failed to parse" in out[:200] or "Failed to fetch" in out[:200]})
        except Exception as e:
            rep["visit"].append({"url": url, "seconds": round(time.time() - t, 2),
                                 "error": "%s: %s" % (type(e).__name__, str(e)[:160])})
        print("[visit %d/%d] %5.1fs %s %s" % (i, min(args.visits, len(visits)), rep["visit"][-1]["seconds"],
                                              "ERR" if rep["visit"][-1].get("error") else "ok", url[:90]), flush=True)
    rep["direct_seconds"] = round(time.time() - t_all, 1)
    return rep


async def mcp(args, searches, visits):
    sys.path.insert(0, ROOT)
    from mcp import StdioServerParameters
    from mcp.client.session import ClientSession
    from mcp.client.stdio import stdio_client
    import json as _json
    auth = _json.load(open(os.path.join(os.path.expanduser("~"), ".claude", "settings.json"),
                          encoding="utf-8")).get("env", {})
    env = dict(os.environ)
    env.update({"PYTHONPATH": ROOT, "HY4_PROBLEM": args.problem,
                "HY4_LIBRARY_ROOT": os.path.abspath(args.library),
                "HY4_LIBRARY": os.path.abspath(args.library_db) if args.library_db else "",
                "HY4_PREFER": os.path.abspath(args.prefer) if args.prefer else "",
                "HY4_VISIT_MODEL": args.flash.replace("[1m]", ""),
                "ANTHROPIC_AUTH_TOKEN": auth.get("ANTHROPIC_AUTH_TOKEN", ""),
                "ANTHROPIC_BASE_URL": auth.get("ANTHROPIC_BASE_URL", "")})
    params = StdioServerParameters(command=sys.executable, args=["-m", "mcp_search.server"],
                                   env=env, cwd=ROOT)
    rep = {"tools": [], "calls": []}
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tl = await session.list_tools()
            rep["tools"] = [t.name for t in tl.tools]
            print("MCP tools:", rep["tools"], flush=True)
            for i, (q, topn) in enumerate(searches[:args.mcp_calls], 1):
                t = time.time()
                try:
                    res = await session.call_tool("search", {"query": q, "topn": topn})
                    txt = "\n".join(c.text for c in res.content if getattr(c, "text", None))
                    r = {"tool": "search", "query": q, "seconds": round(time.time() - t, 2),
                         "results": n_results(txt), "error": bool(getattr(res,"is_error",False)), "chars": len(txt)}
                    cur_pid = page_id(txt)
                    if r["results"] and cur_pid:
                        t2 = time.time()
                        res2 = await session.call_tool("open", {"id": 0, "cursor": cur_pid, "num_lines": 20})
                        txt2 = "\n".join(c.text for c in res2.content if getattr(c, "text", None))
                        r["open_seconds"] = round(time.time() - t2, 2)
                        r["open_error"] = bool(getattr(res2,"is_error",False)) or "Failed" in txt2[:200]
                except Exception as e:
                    r = {"tool": "search", "query": q, "seconds": round(time.time() - t, 2),
                         "error": "%s: %s" % (type(e).__name__, str(e)[:200])}
                rep["calls"].append(r)
                print("[mcp %3d/%d] %5.1fs res=%s %s" % (i, min(args.mcp_calls, len(searches)),
                                                         r.get("seconds"), r.get("results"),
                                                         "ERR " + r["error"] if r.get("error") else ""), flush=True)
            for url, goal in visits[:args.mcp_visits]:
                t = time.time()
                try:
                    res = await session.call_tool("visit", {"url": url, "goal": goal})
                    txt = "\n".join(c.text for c in res.content if getattr(c, "text", None))
                    r = {"tool": "visit", "url": url, "seconds": round(time.time() - t, 2),
                         "chars": len(txt), "error": bool(getattr(res,"is_error",False)) or "Failed" in txt[:200]}
                except Exception as e:
                    r = {"tool": "visit", "url": url, "seconds": round(time.time() - t, 2),
                         "error": "%s: %s" % (type(e).__name__, str(e)[:200])}
                rep["calls"].append(r)
                print("[mcp visit] %5.1fs %s %s" % (r["seconds"], "ERR" if r.get("error") else "ok", url[:80]), flush=True)
    return rep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--problem", default="HYM001")
    ap.add_argument("--pass-name", default="pass_01")
    ap.add_argument("--library", default=DEFAULT_LIBRARY)
    ap.add_argument("--library-db", default="", help="global corpus library.sqlite")
    ap.add_argument("--prefer", default="", help="JSON pid -> [arxiv ids] for the global corpus")
    ap.add_argument("--flash", default="glm-5.3-flash[1m]")
    ap.add_argument("--searches", type=int, default=40)
    ap.add_argument("--open-every", type=int, default=3)
    ap.add_argument("--open-lines", type=int, default=20)
    ap.add_argument("--visits", type=int, default=3)
    ap.add_argument("--mcp-calls", type=int, default=15)
    ap.add_argument("--mcp-visits", type=int, default=1)
    ap.add_argument("--mcp-only", action="store_true")
    ap.add_argument("--out", default=os.path.join(ROOT, "runs", "search_soak", "report.json"))
    a = ap.parse_args()
    searches, visits, files = reference_ops(a.problem, a.pass_name)
    print("reference: %d unique searches, %d visits in %d files" % (len(searches), len(visits), len(files)), flush=True)
    rep = {"problem": a.problem, "pass": a.pass_name,
           "reference_searches": len(searches), "reference_visits": len(visits)}
    if not a.mcp_only:
        rep["direct"] = asyncio.run(direct(a, searches, visits))
        d = rep["direct"]
        print("\nDIRECT search:", stats(d["search"], "seconds"),
              "empty=%d errors=%d" % (sum(1 for r in d["search"] if r.get("empty")),
                                      sum(1 for r in d["search"] if r.get("error"))), flush=True)
        print("DIRECT open:", stats([r["open"] for r in d["search"] if r.get("open") and "seconds" in r["open"]], "seconds"),
              "find:", stats([r["find"] for r in d["search"] if r.get("find")], "seconds"), flush=True)
        print("DIRECT visit:", stats(d["visit"], "seconds"), "total %.1fs" % d["direct_seconds"], flush=True)
    rep["mcp"] = asyncio.run(mcp(a, searches, visits))
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    json.dump(rep, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("report:", a.out, flush=True)


if __name__ == "__main__":
    main()

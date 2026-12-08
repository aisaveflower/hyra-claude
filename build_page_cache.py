# -*- coding: utf-8 -*-
"""Record the pages the reference actually opened/visited, so open/find/visit can replay them.

    python build_page_cache.py --problem HYM001 --pass pass_01
    python build_page_cache.py --all --pass all

The Hy4 transcripts contain, for every `open`, the rendered window (title, URL, `L<n>:` body,
loc and total length) and, for every `find`, the result page (pattern, matches, line numbers).
That is the exact content the model saw, including non-arXiv sites (Springer, ScienceDirect, ECL,
OEIS, INTEGERS, MathOverflow, ...).  This script stores it per problem in
`library/page_cache/<PID>.json`:

    {"pages": {url: {
        "url": ..., "title": ..., "total": <last line index shown by the reference>,
        "windows": [{"loc": a, "num_lines": n, "lines": [...],
                     "total": N, "req_num_lines": <the call's num_lines or null>}],
        "find": {normalized pattern: {"pattern": ..., "lines": [...], "total": M}}}},
     "visits": {url + "\\n" + goal: {"url":..., "goal":..., "answer":...}}}

`windows` keeps every distinct scroll window the reference saw, not only the first one, and
`find` keeps the reference's own find result pages.  The MCP server replays an exact window/find
page when the model asks for the same loc/pattern, so the returned text (including the `of N`
header and absolute `L<n>` numbers) is byte-identical to the reference.

`search` result pages are covered by `library/search_cache/`; this fills the second half of the
information environment.  The MCP server uses it only when HY4_PAGE_CACHE points at it.
"""
import argparse
import glob
import json
import os
import re
import sys
from urllib.parse import unquote

sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.abspath(__file__))
DATASET = (os.environ.get("HY4_DATASET")
           or os.path.join(os.path.dirname(ROOT), "hymath52-hy4-trajectories", "problems"))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import build_tool_chain as btc  # noqa: E402

OPEN_HDR = re.compile(r"^\[(\d+)\]\s+(.*?)\s+\((https?://[^)\s]+)\)", re.S)
FIND_HDR = re.compile(
    r"^\[(\d+)\]\s+Find results for text: `(.*?)` in `(.*?)` "
    r"\((https?://.+?/find\?pattern=.*?)\)\s*\n", re.S)
VIEW = re.compile(r"\*\*viewing lines \[(\d+) - (\d+)\] of (\d+)\*\*")


def result_text(d, kid):
    t = ""
    for b in d.get("res", {}).get(kid, []):
        try:
            arr = json.loads(b)
            t += "\n".join(x.get("text", "") for x in arr if isinstance(x, dict))
        except Exception:
            t += b
    return t


def body_lines(text):
    out, started = [], False
    for line in text.splitlines():
        m = re.match(r"^L(\d+): ?(.*)$", line)
        if m:
            started = True
            out.append(m.group(2))
        elif started:
            out.append(line)
    return out


def norm_url(u):
    return (u or "").strip().rstrip("/").lower()


def norm_pattern(p):
    return " ".join((p or "").lower().split())


def norm_goal(g):
    return " ".join((g or "").lower().split())


def key(url, goal):
    return norm_url(url) + "\n" + norm_goal(goal)


def parse(path, pages, visits):
    try:
        d = btc.parse(path)
    except Exception:
        return
    for tc in d.get("tools", []):
        try:
            args = json.loads(tc.get("args") or "{}")
        except Exception:
            args = {}
        if not isinstance(args, dict):
            args = {}
        name = tc.get("name")
        text = result_text(d, tc.get("kid"))
        vm = VIEW.search(text)
        view = tuple(int(x) for x in vm.groups()) if vm else None

        if name == "mcp__search_tools__open":
            m = OPEN_HDR.match(text.strip())
            if not m or not view:
                continue
            url, title = m.group(3), m.group(2).strip()
            loc, end, total = view
            lines = body_lines(text)
            if end < loc:            # "of 0": an empty page
                lines = []
            req = args.get("num_lines")
            req = int(req) if isinstance(req, (int, float)) and req > 0 else None
            page = pages.setdefault(norm_url(url), {
                "url": url, "title": title, "total": total, "windows": [], "find": {}})
            page["title"] = page.get("title") or title
            page["total"] = max(page.get("total", 0), total)
            page["windows"].append({"loc": loc, "num_lines": max(0, end - loc + 1),
                                    "lines": lines, "total": total, "req_num_lines": req})

        elif name == "mcp__search_tools__find":
            m = FIND_HDR.match(text.strip())
            if not m or not view:
                continue
            pattern, title, shown = m.group(2), m.group(3).strip(), m.group(4)
            page_url = shown.partition("/find?pattern=")[0]
            if not page_url:
                continue
            loc, end, total = view
            lines = body_lines(text)
            page = pages.setdefault(norm_url(page_url), {
                "url": page_url, "title": title, "total": total, "windows": [], "find": {}})
            page["title"] = page.get("title") or title
            page.setdefault("find", {}).setdefault(
                norm_pattern(unquote(pattern)),
                {"pattern": pattern, "lines": lines, "total": total})

        elif name == "mcp__search_tools__visit":
            url = args.get("url")
            if isinstance(url, list):
                url = next((x for x in url if isinstance(x, str)), "")
            goal = args.get("goal") or ""
            if not url or not text.strip():
                continue
            visits.setdefault(key(url, goal), {"url": url, "goal": goal, "answer": text.strip()})


def upgrade_old(pages):
    """A v1 entry has only `lines`; turn it into one window with an unknown total."""
    for p in pages.values():
        if "windows" in p:
            continue
        lines = p.get("lines") or []
        p["windows"] = [{"loc": 0, "num_lines": len(lines), "lines": lines,
                         "total": max(0, len(lines) - 1), "req_num_lines": None}]
        p["total"] = max(0, len(lines) - 1)
        p.pop("lines", None)
        p.setdefault("find", {})


def build(problem, pass_name, fresh=False):
    pages, visits = {}, {}
    base = os.path.join(DATASET, problem, pass_name)
    files = [os.path.join(base, "main.md")] + sorted(glob.glob(os.path.join(base, "subagents", "*.md")))
    for f in files:
        if os.path.isfile(f):
            parse(f, pages, visits)
    out_dir = os.path.join(ROOT, "library", "page_cache")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, problem + ".json")
    old_pages, old_visits, passes = {}, {}, {pass_name}
    if os.path.isfile(out) and not fresh:
        try:
            doc = json.load(open(out, encoding="utf-8"))
            old_pages = doc.get("pages", {})
            old_visits = doc.get("visits", {})
            passes |= set(doc.get("passes", []))
        except Exception:
            pass
    upgrade_old(old_pages)
    for url, p in pages.items():
        old = old_pages.get(url)
        if not old:
            old_pages[url] = p
            continue
        old["title"] = old.get("title") or p.get("title")
        old["total"] = max(old.get("total", 0), p.get("total", 0))
        seen = {(w["loc"], w["num_lines"], w.get("req_num_lines")): w for w in old["windows"]}
        for w in p["windows"]:
            k = (w["loc"], w["num_lines"], w.get("req_num_lines"))
            if k in seen:
                # An old v1 entry guessed `of N` from the window length; the transcript's own
                # header is authoritative and may say the page is much longer (e.g. 6982 lines).
                seen[k]["total"] = max(seen[k].get("total") or 0, w.get("total") or 0)
                if len(w.get("lines") or []) >= len(seen[k].get("lines") or []):
                    seen[k]["lines"] = w["lines"]
            else:
                old["windows"].append(w)
                seen[k] = w
        old.setdefault("find", {})
        for pat, f in p.get("find", {}).items():
            old["find"].setdefault(pat, f)
    old_visits.update(visits)
    json.dump({"problem": problem, "passes": sorted(passes),
               "pages": old_pages, "visits": old_visits},
              open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    nw = sum(len(p.get("windows", [])) for p in pages.values())
    nf = sum(len(p.get("find", {})) for p in pages.values())
    print("%s %s: +%d pages / %d windows / %d find pages (total %d pages)" % (
        problem, pass_name, len(pages), nw, nf, len(old_pages)), flush=True)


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

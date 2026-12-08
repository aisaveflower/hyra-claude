# -*- coding: utf-8 -*-
"""Build a local full-text corpus from the arXiv papers the Hy4 reference trajectories used.

    python build_library.py --extract                 # write library/reference_pass01.json and reference_all.json
    python build_library.py --manifest pass01         # fetch the pass_01 papers into library/GLOBAL
    python build_library.py --manifest all --limit 13274
    python build_library.py --backfill --db library/GLOBAL_P1/library.sqlite
                                                     # replace abstract-only rows with the full text

The corpus is one global SQLite FTS5 library.  Each paper's `score` is the number of problems whose
reference trajectories mention it, so papers shared by several problems rank higher.  A run then
sets HY4_LIBRARY to this DB and HY4_PREFER to the problem's list; the MCP server boosts that
problem's papers in Library.search(prefer=...).

The build is resumable: papers already in the DB are skipped.  Metadata comes from the arXiv API
(50 ids per request, one request every 3.2 s); full texts come from arXiv HTML, ar5iv, or the PDF,
two at a time.  `--backfill` upgrades rows that were stored as title+abstract only (old papers in
fast mode) to full text, trying arXiv HTML, ar5iv HTML and finally the PDF.
"""
import argparse
import asyncio
import collections
import glob
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding="utf-8")

from mcp_search import browser as tb
from mcp_search import library as L
from mcp_search.library import Library, parse_entries

ROOT = os.path.dirname(os.path.abspath(__file__))
DATASET = (os.environ.get("HY4_DATASET")
           or os.path.join(os.path.dirname(ROOT), "hymath52-hy4-trajectories", "problems"))
LIBRARY = os.path.join(ROOT, "library")
ARXIV_PAT = re.compile(
    r"(?:arxiv\.org/(?:abs|html|pdf)/|ar5iv\.labs\.arxiv\.org/html/|10\.48550/arxiv\.|arXiv:)"
    r"(\d{4}\.\d{4,5}|[a-z\-]+/\d{7})", re.I)


def problems():
    return sorted(os.path.basename(p)[:6]
                  for p in glob.glob(os.path.join(ROOT, "problems", "HYM*.prompt.txt")))


def extract(kind):
    """kind='pass01' -> each problem's pass_01 files; 'all' -> all eight passes."""
    per = {}
    for pid in problems():
        pat = os.path.join(DATASET, pid, "pass_01" if kind == "pass01" else "pass_*", "**", "*.md")
        ids = set()
        for f in glob.glob(pat, recursive=True):
            t = open(f, encoding="utf-8", errors="replace").read()
            ids |= {m.group(1).lower() for m in ARXIV_PAT.finditer(t)}
        per[pid] = sorted(ids)
    path = os.path.join(LIBRARY, "reference_%s.json" % kind)
    os.makedirs(LIBRARY, exist_ok=True)
    json.dump(per, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    n = len(set().union(*per.values())) if per else 0
    print("wrote %s: %d problems, %d unique arXiv ids" % (path, len(per), n), flush=True)
    return per


def load_manifest(name):
    if name.endswith(".json") and os.path.isfile(name):
        path = name
    else:
        path = os.path.join(LIBRARY, "reference_%s.json" % name)
        if not os.path.isfile(path):
            alt = os.path.join(ROOT, "data", "reference_%s.json" % name)
            if os.path.isfile(alt):
                path = alt
    per = json.load(open(path, encoding="utf-8"))
    return {k: [str(x).lower() for x in v] for k, v in per.items()}


async def metadata(batch):
    await L.pace_arxiv()
    try:
        r = await tb._get(L.ARXIV_API, params={"id_list": ",".join(batch), "max_results": len(batch)},
                          timeout=60)
        if r.status_code == 200:
            return parse_entries(r.text)
    except Exception:
        pass
    return []


def abstract_page(m):
    """Title + authors + abstract as a Page: what the local corpus holds for old papers whose PDF
    is slow and whose body phrases the reference rarely quoted."""
    aid = m["arxiv_id"]
    title = m.get("title") or aid
    text = "\n\n".join(x for x in (title, m.get("authors") or "", m.get("summary") or "") if x)
    if not text.strip():
        return None
    page = tb.Page(url="https://arxiv.org/abs/%s" % aid, title=title, text=text)
    page.format = L.PAGE_FORMAT
    return page


async def build(per, db, limit, lanes, log_every, fast=True, abstract_before_year=2023):
    counts = collections.Counter()
    for ids in per.values():
        counts.update(ids)
    order = sorted(counts, key=lambda x: (-counts[x], x))
    if limit:
        order = order[:limit]
    os.makedirs(os.path.dirname(db), exist_ok=True)
    lib = Library(db, create=True)
    todo = [x for x in order if not lib.has(x)]
    print("manifest: %d unique, %d already stored, %d to fetch" % (len(order), len(order) - len(todo), len(todo)),
          flush=True)

    # Metadata in batches of 50.
    metas = {}
    t0 = time.time()
    for i in range(0, len(todo), 50):
        batch = todo[i:i + 50]
        got = await metadata(batch)
        for m in got:
            metas[m["arxiv_id"].lower()] = m
        for x in batch:
            metas.setdefault(x, {"arxiv_id": x, "version": "", "title": x, "authors": "",
                                 "published": "", "summary": "", "categories": []})
        if i % 500 == 0:
            print("  metadata %d/%d (%.0f min)" % (i, len(todo), (time.time() - t0) / 60), flush=True)

    state = {"i": 0, "ok": 0, "fail": 0}
    lock = asyncio.Lock()

    async def worker():
        while True:
            async with lock:
                if state["i"] >= len(todo):
                    return
                aid = todo[state["i"]]
                state["i"] += 1
            m = metas[aid]
            year = (m.get("published") or "")[:4]
            try:
                # Fast corpus: arXiv's own HTML exists only from late 2023.  For a modern paper
                # try that one URL (no ar5iv, no PDF); for an old paper, or when the HTML is not
                # there, store title+authors+abstract.  This is the difference between a corpus in
                # minutes and one in hours.
                if not fast:
                    page = await L.fulltext(m)
                    meta = m
                elif year.isdigit() and int(year) < abstract_before_year:
                    page = abstract_page(m)
                    meta = m
                else:
                    page = await L.fetch_text("https://arxiv.org/html/%s" % aid)
                    if page is not None:
                        if page.version:
                            meta = dict(m, version=page.version)
                        else:
                            meta = m
                    else:
                        page = abstract_page(m)
                        meta = m
            except Exception:
                page = None
                meta = m
            if page is None:
                state["fail"] += 1
            else:
                try:
                    lib.put(meta, page, seed=1, score=counts[aid], src="reference")
                    state["ok"] += 1
                except Exception as e:
                    print("  store %s failed: %s" % (aid, e), flush=True)
                    state["fail"] += 1
            done = state["ok"] + state["fail"]
            if done % log_every == 0:
                print("  full texts: %d stored, %d unavailable, %d/%d (%.0f min)" % (
                    state["ok"], state["fail"], state["i"], len(todo), (time.time() - t0) / 60), flush=True)

    await asyncio.gather(*[worker() for _ in range(max(1, lanes))])
    print("done: %s in %.0f min" % (json.dumps(lib.stats()), (time.time() - t0) / 60), flush=True)


async def backfill(db, limit, lanes, log_every, allow_pdf=True, only_ids=None, shard=(0, 1)):
    """Replace title+abstract rows with the full text (arXiv HTML, ar5iv HTML, then the PDF).

    Selection is by URL: rows stored by `abstract_page` have an `/abs/` URL, while a full text is
    stored under `/html/`, ar5iv's `/html/` or `/pdf/`.  A failed fetch leaves the abstract in
    place, so the task is resumable and never makes the corpus worse.  `only_ids` restricts the
    work to one problem's papers, which is how a run gets full text for the papers it needs first.
    `shard=(i, n)` takes every n-th row starting at i, so several processes can share one database.
    """
    lib = Library(db, False)
    # Bulk writes: WAL plus batched commits.  `put` updates the FTS body and a page file per
    # paper; committing each one fsyncs an 848 MB database and dominated the whole backfill.
    try:
        lib.db.commit()
        lib.db.execute("PRAGMA journal_mode=WAL")
        lib.db.execute("PRAGMA synchronous=NORMAL")
        lib.db.execute("PRAGMA temp_store=MEMORY")
        lib.db.execute("PRAGMA cache_size=-200000")
        lib.db.execute("PRAGMA busy_timeout=30000")
    except Exception:
        pass
    rows = lib.db.execute(
        "SELECT arxiv_id, version, title, authors, year, abstract, categories, seed, score, src, url "
        "FROM papers WHERE url LIKE '%/abs/%' ORDER BY score DESC, arxiv_id").fetchall()
    if only_ids:
        rows = [r for r in rows if r[0].lower() in only_ids]
    if limit:
        rows = rows[:limit]
    if shard and shard[1] > 1:
        rows = rows[shard[0]::shard[1]]
    print("backfill: %d abstract-only papers in %s (shard %d/%d)" % (
        len(rows), db, (shard[0] + 1) if shard else 1, shard[1] if shard else 1), flush=True)
    state = {"i": 0, "ok": 0, "fail": 0}
    lock = asyncio.Lock()
    t0 = time.time()

    async def worker():
        while True:
            async with lock:
                if state["i"] >= len(rows):
                    return
                row = rows[state["i"]]
                state["i"] += 1
            aid, ver, title, authors, year, abstract, cats, seed, score, src, _url = row
            m = {"arxiv_id": aid, "version": ver or "", "title": title or aid,
                 "authors": authors or "", "published": ("%s-01-01" % year) if year else "",
                 "summary": abstract or "",
                 "categories": [x for x in (cats or "").split(",") if x]}
            try:
                idx = state["i"]
                page = await L.fulltext(m, allow_pdf=allow_pdf, prefer_ar5iv=(idx % 2 == 1))
            except Exception as e:
                print("  backfill %s failed: %s" % (aid, e), flush=True)
                page = None
            if page is not None and "ar5iv" in (page.url or ""):
                # Store it under arXiv's own address so open("arxiv.org/html/<id>") finds it.
                page.url = "https://arxiv.org/html/%s" % aid
            if page is None:
                state["fail"] += 1
            else:
                try:
                    lib.put(m, page, seed=seed or 0, score=score, src=src or "reference", commit=False)
                    state["ok"] += 1
                    if state["ok"] % 25 == 0:
                        lib.db.commit()
                    print("  full %s: %d chars" % (aid, sum(len(x) for x in page.lines)), flush=True)
                except Exception as e:
                    try:
                        lib.db.rollback()
                    except Exception:
                        pass
                    print("  store %s failed: %s" % (aid, e), flush=True)
                    state["fail"] += 1
            done = state["ok"] + state["fail"]
            if done % log_every == 0:
                print("  backfill: %d full, %d unavailable, %d/%d (%.0f min)" % (
                    state["ok"], state["fail"], state["i"], len(rows), (time.time() - t0) / 60), flush=True)

    await asyncio.gather(*[worker() for _ in range(max(1, lanes))])
    try:
        lib.db.commit()
    except Exception:
        pass
    print("backfill done: %s in %.0f min" % (json.dumps(lib.stats()), (time.time() - t0) / 60), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--extract", choices=["pass01", "all"], default=None)
    ap.add_argument("--manifest", default="pass01", help="pass01, all, or a JSON path")
    ap.add_argument("--db", default=os.path.join(LIBRARY, "GLOBAL", "library.sqlite"))
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--lanes", type=int, default=4)
    ap.add_argument("--log-every", type=int, default=100)
    ap.add_argument("--slow", action="store_true", help="also fetch PDFs when HTML/ar5iv are unavailable")
    ap.add_argument("--abstract-before-year", type=int, default=2023,
                    help="store title+authors+abstract (no HTML/ar5iv fetch) for papers older than this")
    ap.add_argument("--backfill", action="store_true",
                    help="re-fetch full text for rows stored as title+abstract (see docstring)")
    ap.add_argument("--problem", default="",
                    help="with --backfill: only this problem's reference papers (e.g. HYM002)")
    ap.add_argument("--no-pdf", action="store_true", help="with --backfill: stop at ar5iv, no PDF fallback")
    ap.add_argument("--shard", default="",
                    help="with --backfill: i/n, take every n-th row starting at i (several processes)")
    a = ap.parse_args()
    if a.extract:
        extract(a.extract)
        return
    if a.backfill:
        only = None
        if a.problem:
            only = {str(x).lower() for x in load_manifest("pass01").get(a.problem, [])}
            print("restrict backfill to %s: %d arXiv ids" % (a.problem, len(only)), flush=True)
        shard = (0, 1)
        if a.shard:
            try:
                i, n = a.shard.split("/")
                shard = (int(i), int(n))
                if not (0 <= shard[0] < shard[1]):
                    raise ValueError
            except ValueError:
                raise SystemExit("--shard must be i/n with 0 <= i < n")
        asyncio.run(backfill(os.path.abspath(a.db), a.limit, a.lanes, a.log_every,
                             allow_pdf=not a.no_pdf, only_ids=only, shard=shard))
        return
    per = load_manifest(a.manifest)
    asyncio.run(build(per, os.path.abspath(a.db), a.limit, a.lanes, a.log_every,
                      fast=not a.slow, abstract_before_year=a.abstract_before_year))


if __name__ == "__main__":
    main()

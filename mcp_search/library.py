# -*- coding: utf-8 -*-
"""A local full-text library of arXiv papers, built per problem.

In the Hy4 trajectories 63% of the searches are long quoted phrases, nearly always a sentence
from an arXiv paper that a web engine finds through its full text. The scholarly APIs reachable
from this network search metadata only (title, abstract, review), so those searches failed. This
library is the local answer: the arXiv papers around a problem are fetched once (full text from
arXiv HTML, ar5iv or the PDF) into a SQLite FTS5 index, and searches are answered from the full
text first. The queries are read the way a web engine reads them: quoted phrases must occur
verbatim, the other words must all occur, "A OR B" gives alternatives, "site:" picks a site.

    python -m hy4repro.library warm --problem HYM001 [--max 300]            # first, small library
    python -m hy4repro.library grow --problem HYM001 --target 4000          # widen it (hours, resumable)
    python -m hy4repro.library search --problem HYM001 '"Theorem 9" "non-k-gonal-pyramidal"'
    python -m hy4repro.library stats --problem HYM001

The library is read-only while agents run, so that variants can be compared on the same corpus.
"""
import argparse
import asyncio
import collections
import json
import math
import os
import re
import sqlite3
import sys
import time
import xml.etree.ElementTree as ET

from . import browser as tb

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB_ROOT = os.environ.get("HY4_LIBRARY_ROOT") or os.path.join(ROOT, "library")
ARXIV_API = "http://export.arxiv.org/api/query"
ATOM = "{http://www.w3.org/2005/Atom}"
PAUSE = 3.2                 # arXiv asks for at most one request every three seconds
PDF_MIN_CHARS = 2500          # below this a page is a notice, not a paper (short papers are short)
HTML_MIN_CHARS = 2500

# Words of a problem statement that say nothing about its subject.
GENERIC = {"integer", "integers", "positive", "prove", "disprove", "progress", "problem", "statement",
           "external", "partial", "result", "results", "verify", "hypotheses", "satisfied", "define",
           "defined", "every", "where", "following", "formula", "consider", "given", "minimum", "maximum",
           "increasing", "order", "solution", "complete", "completely", "trying", "best", "breakthrough"}
GENERIC |= {w + "s" for w in list(GENERIC)}
GENERIC |= {"search", "literature", "extensively", "identify", "potentially", "useful", "without", "restricting",
            "yourself", "original", "otherwise", "please", "related", "articles", "papers", "similar",
            "known", "whether", "published", "explicit", "expression", "expressions", "exactly",
            "exact", "holds", "hold", "find", "show", "state", "cite", "cases", "case", "note", "notes",
            "number", "numbers", "integer", "value", "values", "compute", "computing", "count", "counting"}

# Words a web engine ignores when they are not quoted.
STOPWORDS = {"the", "of", "and", "in", "a", "an", "to", "is", "are", "for", "on", "with", "by", "from", "that",
             "this", "it", "as", "at", "be", "was", "were", "which", "their", "its", "there", "then", "than",
             "into", "such", "can", "if", "we", "you", "any", "all", "about", "via", "per", "what", "when"}

ASK = """You are preparing an arXiv literature search for a mathematics problem. List 24 short search queries (2-4 words each) that would find arXiv papers related to it: the named objects of the problem, standard names for the constructions and sequences involved, classical theorems and methods of the area, and neighbouring questions. Do not solve the problem. Output one query per line, lowercase, no numbering, no quotes, no commentary.

Problem:
"""

ASK_BROAD = """You are building the literature base for a mathematics problem: a full-text search library of arXiv papers, meant to play the role a web search engine would. List 70 short arXiv search queries (2-4 words each, lowercase) that together cover the literature around the problem as broadly as a web search would: the named objects and their synonyms, standard names of the constructions, sequences and functions involved, classical theorems and methods of the area, neighbouring questions and generalisations, the subfield's usual keywords, and the subjects the authors of such work typically write on. Broaden well beyond the literal statement. Do not solve the problem. One query per line, no numbering, no quotes, no commentary.

Problem:
"""


def norm_text(s):
    """Text as the index sees it: LaTeX spellings of symbols become the symbols, as in a PDF."""
    return tb._latex_symbols(s).replace("$", " ")


def tokens(s):
    return [t.lower() for t in re.findall(r"[^\W_]+", s, re.UNICODE)]


def arxiv_id_of(url):
    m = re.search(r"arxiv\.org/abs/((?:[\w\-]+/)?\d{7}|\d{4}\.\d{4,5})(v\d+)?", url or "")   # 1501.04121 or math/0201001
    return (m.group(1), m.group(2) or "") if m else (None, None)


# ---- queries, read the way a web engine reads them ---------------------------
def parse_query(query):
    """(site, phrases, groups): a `site:` filter; the quoted phrases as token lists, each of which
    must occur verbatim; and the other words as groups of alternatives, every group of which must
    occur ("Lambek Moser OR Beatty theorem" -> Lambek AND (Moser OR Beatty) AND theorem)."""
    query = query or ""
    site = None
    m = re.search(r"\bsite:([^\s]+)", query)
    if m:
        site = m.group(1).lower().rstrip("/")
        site = site[4:] if site.startswith("www.") else site
        query = query[:m.start()] + " " + query[m.end():]
    phrases = [t for t in (tokens(norm_text(p)) for p in re.findall(r'"([^"]+)"', query)) if t]
    rest = re.sub(r'"[^"]+"', " ", query)
    groups, join = [], None
    for w in re.split(r"\s+", rest.strip()):
        if not w:
            continue
        if w == "OR":
            if groups:
                join = len(groups) - 1
            continue
        toks = tokens(norm_text(w))
        if not toks or (len(toks) == 1 and toks[0] in STOPWORDS):
            continue
        if join == len(groups) - 1:
            groups[-1].append(toks)
            join = None
        else:
            groups.append([toks])
    return site, phrases, groups


def _quoted(toks):
    return '"%s"' % " ".join(toks)


def match_expr(phrases, groups):
    """Strict first; then, because the corpus is small where the web is large, step by step looser."""
    strict = [_quoted(p) for p in phrases] + [
        "(" + " OR ".join(_quoted(a) for a in g) + ")" if len(g) > 1 else _quoted(g[0]) for g in groups]
    out = [" AND ".join(strict)]
    if phrases and groups:
        out.append(" AND ".join(_quoted(p) for p in phrases))
    if len(phrases) > 1:
        out.append(" OR ".join(_quoted(p) for p in phrases))
    if not phrases and len(groups) > 1:
        out.append(" AND ".join(_quoted(g[0]) for g in groups[:2]))
    return [e for e in out if e]


class Library:
    def __init__(self, path, create):
        if not create and not os.path.isfile(path):
            raise FileNotFoundError(path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.path = path
        self.pages_dir = os.path.join(os.path.dirname(path), "pages")
        os.makedirs(self.pages_dir, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS papers(
                pid INTEGER PRIMARY KEY, arxiv_id TEXT UNIQUE, version TEXT, title TEXT, authors TEXT,
                year TEXT, abstract TEXT, categories TEXT, url TEXT, seed INTEGER DEFAULT 0,
                n_chars INTEGER DEFAULT 0, added_at TEXT);
            CREATE TABLE IF NOT EXISTS pages(url_key TEXT PRIMARY KEY, arxiv_id TEXT);
            CREATE VIRTUAL TABLE IF NOT EXISTS papers_fts USING fts5(
                title, authors, abstract, body, tokenize='unicode61 remove_diacritics 2');
        """)
        have = {r[1] for r in self.db.execute("PRAGMA table_info(papers)")}
        if "score" not in have:        # how strongly the paper is tied to the problem (query hits)
            self.db.execute("ALTER TABLE papers ADD COLUMN score REAL DEFAULT 30")
        if "src" not in have:
            self.db.execute("ALTER TABLE papers ADD COLUMN src TEXT DEFAULT ''")
        self.db.commit()

    @classmethod
    def open(cls, problem_id, create=False):
        path = os.path.join(LIB_ROOT, problem_id, "library.sqlite")
        try:
            return cls(path, create)
        except FileNotFoundError:
            return None

    # ---- writing ------------------------------------------------------
    def has(self, arxiv_id):
        return self.db.execute("SELECT 1 FROM papers WHERE arxiv_id=?", (arxiv_id,)).fetchone() is not None

    def put(self, meta, page, seed=0, score=None, src="", commit=True):
        body = norm_text("\n".join(page.lines))
        score = meta.get("score", 30) if score is None else score
        self.db.execute(
            "INSERT INTO papers(arxiv_id, version, title, authors, year, abstract, categories, url, seed, n_chars, added_at, "
            "score, src) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(arxiv_id) DO UPDATE SET version=excluded.version, "
            "title=excluded.title, authors=excluded.authors, year=excluded.year, abstract=excluded.abstract, "
            "categories=excluded.categories, url=excluded.url, n_chars=excluded.n_chars, score=max(papers.score, excluded.score)",
            (meta["arxiv_id"], meta.get("version", ""), meta.get("title", ""), meta.get("authors", ""),
             meta.get("published", "")[:4], meta.get("summary", ""), ",".join(meta.get("categories", [])),
             page.url, seed, len(body), time.strftime("%Y-%m-%d %H:%M:%S"), score, src))
        pid = self.db.execute("SELECT pid FROM papers WHERE arxiv_id=?", (meta["arxiv_id"],)).fetchone()[0]
        self.db.execute("DELETE FROM papers_fts WHERE rowid=?", (pid,))
        self.db.execute("INSERT INTO papers_fts(rowid, title, authors, abstract, body) VALUES(?,?,?,?,?)",
                        (pid, norm_text(meta.get("title", "")), meta.get("authors", ""), norm_text(meta.get("summary", "")), body))
        with open(page_file(self.pages_dir, meta["arxiv_id"]), "w", encoding="utf-8") as f:
            json.dump({"url": page.url, "title": page.title, "text": page.text, "links": page.links,
                       "format": getattr(page, "format", 1), "version": getattr(page, "version", "")}, f, ensure_ascii=False)
        self.db.execute("INSERT OR REPLACE INTO pages(url_key, arxiv_id) VALUES(?,?)", (tb._url_key(page.url), meta["arxiv_id"]))
        if commit:
            self.db.commit()

    # ---- reading ------------------------------------------------------
    def url_of(self, arxiv_id):
        row = self.db.execute("SELECT url FROM papers WHERE arxiv_id=?", (arxiv_id,)).fetchone()
        return row[0] if row else None

    def page(self, url):
        row = self.db.execute("SELECT arxiv_id FROM pages WHERE url_key=?", (tb._url_key(url),)).fetchone()
        if not row:
            return None
        try:
            with open(page_file(self.pages_dir, row[0]), encoding="utf-8") as f:
                d = json.load(f)
        except Exception:
            return None
        # pages stored before the converter dropped markdown heading marks
        return tb.Page(url=url, title=d.get("title", ""), text=re.sub(r"(?m)^#{1,6}\s+", "", d.get("text", "")),
                       links=d.get("links") or {})

    def search(self, query, limit=8, prefer=()):
        """Papers matching the query as a web engine would match pages: every quoted phrase
        verbatim and every other word present, the best first."""
        site, phrases, groups = parse_query(query)
        if site and not site.endswith("arxiv.org"):
            return []                                   # another site: nothing of it is in the library
        if not phrases and not groups:
            return []
        rows = []
        for expr in match_expr(phrases, groups):
            rows = self.db.execute(
                "SELECT p.arxiv_id, p.title, p.authors, p.year, p.url, p.score, bm25(papers_fts) AS s, "
                "snippet(papers_fts, 3, '[', ']', ' … ', 26) AS sn FROM papers_fts JOIN papers p ON p.pid = papers_fts.rowid "
                "WHERE papers_fts MATCH ? ORDER BY s LIMIT 80", (expr,)).fetchall()
            if rows:
                break
        if not rows:
            return []
        terms = [_norm_join(p) for p in phrases] + [_norm_join(a) for g in groups for a in g]
        scored = []
        for aid, title, authors, year, url, score, s, sn in rows:
            head = tb._norm(title + " " + authors)
            in_head = sum(1 for t in terms if t in head)
            rank = (6.0 if aid in prefer else 0.0) + min(3.0, math.log10(1.0 + (score or 0))) \
                + 2.0 * in_head / max(1, len(terms)) + 1.0 / (1.0 + abs(s))
            scored.append((rank, aid, title, authors, year, url, sn))
        scored.sort(key=lambda r: (-r[0], r[1]))
        out = []
        for _, aid, title, authors, year, url, sn in scored[:limit]:
            sn = " ".join(sn.replace("[", "").replace("]", "").split())
            out.append({"title": title or url, "url": url,
                        "snippet": tb._meta_snippet([a for a in (authors or "").split("; ") if a][:3], year, None,
                                                    "… %s …" % sn),
                        "text": title + " " + (authors or "") + " " + sn, "src": "id"})
        return out

    def reindex(self):
        """Rebuild the full-text index from the stored pages (after a change in normalisation)."""
        self.db.execute("DELETE FROM papers_fts")
        for aid, url in self.db.execute("SELECT arxiv_id, url FROM papers").fetchall():
            page = self.page(url)
            if page is None:
                continue
            pid = self.db.execute("SELECT pid FROM papers WHERE arxiv_id=?", (aid,)).fetchone()[0]
            self.db.execute("INSERT INTO papers_fts(rowid, title, authors, abstract, body) SELECT pid, title, authors, abstract, '' FROM papers WHERE arxiv_id=?", (aid,))
            self.db.execute("UPDATE papers_fts SET body=? WHERE rowid=?", (norm_text(page.text), pid))
        self.db.commit()

    def stats(self):
        n, chars, seeds = self.db.execute("SELECT count(*), sum(n_chars), sum(seed) FROM papers").fetchone()
        return {"papers": n or 0, "chars": chars or 0, "seed_papers": seeds or 0,
                "mb": round(os.path.getsize(self.path) / 1e6, 1)}


def say(msg):
    print(msg, flush=True)          # progress must reach the log file as it happens


def page_file(pages_dir, arxiv_id):
    """Where a paper's page is stored ("math/0201001" has a slash of its own)."""
    return os.path.join(pages_dir, re.sub(r"[^\w]", "_", arxiv_id) + ".json")


def _norm_join(toks):
    return "".join(toks)


# ---- building --------------------------------------------------------------
_next_ok = {}


async def pace(host, seconds=PAUSE):
    """At most one request per `seconds` to a host, whatever else is going on."""
    async with tb._search_lock:
        now = time.time()
        wait = _next_ok.get(host, 0.0) - now
        _next_ok[host] = max(now, _next_ok.get(host, 0.0)) + seconds
    if wait > 0:
        await asyncio.sleep(wait)


async def pace_arxiv():
    async with tb._search_lock:                 # the arXiv API, as used by the agents' searches
        wait = tb._arxiv_next[0] - time.time()
        if wait > 0:
            await asyncio.sleep(wait)
        tb._arxiv_next[0] = time.time() + PAUSE


def parse_entries(xml_text):
    out = []
    try:
        root = ET.fromstring(xml_text)
    except Exception:
        return out
    for e in root.findall(ATOM + "entry"):
        url = (e.findtext(ATOM + "id") or "").strip()
        aid, ver = arxiv_id_of(url)
        title = " ".join((e.findtext(ATOM + "title") or "").split())
        if not aid or not title:
            continue
        cats = [c.get("term", "") for c in e.findall(ATOM + "category")]
        out.append({"arxiv_id": aid, "version": ver, "title": title,
                    "authors": "; ".join(" ".join((a.findtext(ATOM + "name") or "").split()) for a in e.findall(ATOM + "author")[:6]),
                    "published": (e.findtext(ATOM + "published") or "")[:10],
                    "summary": " ".join((e.findtext(ATOM + "summary") or "").split()), "categories": cats})
    return out


async def api_query(search_query, start=0, n=100, sort="relevance"):
    await pace_arxiv()
    try:
        r = await tb._get(ARXIV_API, params={"search_query": search_query, "start": start, "max_results": n,
                                            "sortBy": sort, "sortOrder": "descending"}, timeout=60)
    except Exception:
        return []
    return parse_entries(r.text) if r.status_code == 200 else []


async def arxiv_search(q, n):
    """Papers of the mathematics categories matching a short query, most relevant first. The API
    ANDs every word, and a stray "of" or "the" then empties the result: such words are dropped."""
    words = [w for w in re.findall(r"[^\W_]+", q) if w.lower() not in STOPWORDS][:5]
    if not words:
        return []
    form = " AND ".join("all:" + w for w in words)      # every word somewhere in the paper, ranked by relevance
    if n <= 100:
        return await api_query("(%s) AND cat:math.*" % form, 0, n)
    out = []
    for start in range(0, n, 100):
        got = await api_query("(%s) AND cat:math.*" % form, start, min(100, n - start))
        out += got
        if len(got) < 100:
            break
    return out


def problem_terms(text):
    """The distinctive words of a problem statement (the statement only, not the instructions
    around it)."""
    body = text.split("## Problem", 1)[-1]
    body = re.split(r"\n\s*\n(?:Partial progress|Please|You need)", body, 1)[0]
    body = re.sub(r"\\[a-zA-Z]+", " ", body)
    out = []
    for w in re.findall(r"[A-Za-z][A-Za-z\-]{5,}", body.lower()):
        if w not in GENERIC and w not in out:
            out.append(w)
    return out[:14]


def llm_queries(problem_text, ask=ASK, limit=24):
    """Topic queries a reader of the problem would think of: a few cheap calls, thinking off. Asked
    again when the answer carries too few usable lines (the model sometimes writes a long preface)."""
    import openai
    client = openai.OpenAI(api_key=os.environ["deepseek"], base_url="https://api.deepseek.com/v1",
                           http_client=openai.DefaultHttpxClient(trust_env=False, timeout=240), max_retries=2)
    out = []
    for attempt in range(3):
        try:
            r = client.chat.completions.create(
                model="deepseek-flash", messages=[{"role": "user", "content": ask + problem_text}],
                temperature=0.8 if attempt == 0 else 0.3, max_tokens=9000, extra_body={"thinking": {"type": "disabled"}})
            text = r.choices[0].message.content or ""
        except Exception as e:
            print("  (no model-generated queries: %s %s)" % (type(e).__name__, str(e)[:120]), flush=True)
            if getattr(e, "status_code", None) in (400, 401, 402, 403):
                break
            continue
        out = []
        for line in text.split("\n"):
            q = re.sub(r"^[\s\-\*\d\.\)\"'`]+", "", line).strip().strip('"').lower()
            if 2 <= len(q.split()) <= 5 and len(q) <= 50 and re.search(r"[a-z]{3}", q) and q not in out \
                    and not any(x in q for x in (":", "*", "queries", "query")):
                out.append(q)
        if len(out) >= min(10, limit):
            break
        print("  (the model listed %d usable queries; asking again)" % len(out), flush=True)
    return out[:limit]


STUB_MARKERS = ("no document for", "html is not available", "conversion failed", "could not convert",
                "is experiencing", "too many requests", "rate limit", "submission history")
PAGE_FORMAT = 2               # 2: arXiv's own page of the latest version, without the site's boilerplate


def version_of(html_or_text):
    """The version a full text says it is ("arXiv:1207.5633v1 [math.NT]"): what was actually served,
    not what the search API listed when the paper was first found."""
    m = re.search(r"arXiv:\S+?(v\d+)\s*\[", re.sub(r"<[^>]+>", " ", html_or_text or ""))
    return m.group(1) if m else ""


_bad_streak = [0]            # fetches failed in a row for reasons other than "not there"


async def fetch_text(url):
    """One full text as a Page (HTML or PDF), paced per host; None when it is not there. The line
    being bad or arXiv throttling is waited out, so that one bad hour leaves no holes in the library."""
    host = tb.domain_of(url)
    for attempt in range(4):
        await pace(host)
        try:
            r = await tb._get(url, timeout=60)
            status = r.status_code
        except Exception:
            r, status = None, 0
        if status not in (0, 403, 429) and status < 500:
            break
        _bad_streak[0] += 1
        if _bad_streak[0] >= 8:
            print("  (%d fetches in a row failed: %s may be throttling; waiting 3 minutes)" % (_bad_streak[0], host), flush=True)
            await asyncio.sleep(180)
            _bad_streak[0] = 0
        if attempt == 3:
            return None
        await asyncio.sleep(30 * (attempt + 1))
    else:
        return None
    _bad_streak[0] = 0
    if r is None or status != 200:
        return None
    if "/abs/" in str(r.url):            # ar5iv sends papers it has not converted back to arXiv's abstract page
        return None
    try:
        if "pdf" in (r.headers.get("content-type") or "").lower() or r.content[:5] == b"%PDF-":
            page = tb._pdf_to_page(url, r.content, max_lines=10 ** 9)
            ok = len(page.lines) >= 20 and sum(len(l) for l in page.lines) > PDF_MIN_CHARS
            page.version = version_of(page.plain()[:4000])
        else:
            page = tb._html_to_page(url, r.text, max_lines=10 ** 9)   # the library keeps the whole paper
            ok = len(page.lines) >= 20 and sum(len(l) for l in page.lines) > HTML_MIN_CHARS
            page.version = version_of(r.text)      # arXiv prints it in the banner above the paper
    except Exception:
        return None
    # a real paper, not a "no HTML for this paper" notice or a converter's error page
    if not ok or tb._blocked(page) or any(m in page.plain()[:3000] for m in STUB_MARKERS):
        return None
    page.format = PAGE_FORMAT
    return page


async def fulltext(meta, allow_pdf=True, abstract_fallback=False, prefer_ar5iv=False):
    """The full text of the paper's latest version: arXiv's own HTML first (its address without a
    version number always serves the newest one, and arXiv has converted papers back to 2007),
    otherwise ar5iv's conversion, otherwise the PDF.

    `prefer_ar5iv=True` swaps the first two: ar5iv is a different host, so a bulk backfill can use
    both hosts' rate limits instead of serialising every paper on arxiv.org.
    `allow_pdf=False` skips the PDF fallback (the slow path); with `abstract_fallback=True` a paper
    with no HTML/ar5iv page is stored as its title + authors + abstract instead of being dropped.
    """
    aid = meta["arxiv_id"]
    urls = ["https://arxiv.org/html/%s" % aid, "https://ar5iv.labs.arxiv.org/html/%s" % aid,
            "https://arxiv.org/pdf/%s" % aid]
    if prefer_ar5iv:
        urls = [urls[1], urls[0], urls[2]]
    if not allow_pdf:
        urls = [u for u in urls if "/pdf/" not in u]
    for url in urls:
        page = await fetch_text(url)
        if page is not None:
            if page.version:
                meta["version"] = page.version
            return page
    if abstract_fallback:
        title = meta.get("title") or aid
        text = "\n\n".join(x for x in (title, meta.get("authors") or "", meta.get("summary") or "") if x)
        if text.strip():
            page = tb.Page(url="https://arxiv.org/abs/%s" % aid, title=title, text=text)
            page.format = PAGE_FORMAT
            return page
    return None


def _fresh(lib, aid, url):
    """Whether the stored page was taken in the current format and is the one the index holds (and so
    need not be fetched again)."""
    try:
        with open(page_file(lib.pages_dir, aid), encoding="utf-8") as f:
            d = json.load(f)
        return d.get("format") == PAGE_FORMAT and d.get("url") == url
    except Exception:
        return False


async def refresh(lib, log=say):
    """Take the pages stored in an older format again: arXiv's own HTML of the latest version
    (ar5iv's conversions can lag a version or two behind), the paper without the site's boilerplate."""
    rows = [(aid, ver, title, authors, year, abstract, seed, score, src)
            for aid, ver, title, authors, year, abstract, seed, score, src, url in lib.db.execute(
                "SELECT arxiv_id, version, title, authors, year, abstract, seed, score, src, url FROM papers").fetchall()
            if not _fresh(lib, aid, url)]
    log("refreshing %d stored pages (older format or not from arXiv's own HTML)" % len(rows))
    state = {"i": 0, "ok": 0, "failed": 0, "t0": time.time()}

    async def worker():
        # two of them: requests to a host stay one every PAUSE seconds, but one paper is converted
        # while the next one is downloading
        while state["i"] < len(rows):
            aid, ver, title, authors, year, abstract, seed, score, src = rows[state["i"]]
            state["i"] += 1
            meta = {"arxiv_id": aid, "version": ver, "title": title, "authors": authors, "published": year,
                    "summary": abstract, "categories": []}
            page = await fulltext(meta)
            if page is None:
                state["failed"] += 1               # e.g. a withdrawn paper: the stored page stays as it is
                continue
            try:
                lib.put(meta, page, seed=seed, score=score, src=src)
                lib.db.execute("DELETE FROM pages WHERE arxiv_id=? AND url_key<>?", (aid, tb._url_key(page.url)))
                lib.db.commit()
                state["ok"] += 1
            except Exception as e:
                log("  could not refresh %s: %s" % (aid, e))
            if state["ok"] % 100 == 0 and state["ok"]:
                log("  refreshed %d (%.0f min)" % (state["ok"], (time.time() - state["t0"]) / 60))

    await asyncio.gather(*[worker() for _ in range(2)])
    log("refreshed %d of %d (%d had no newer source, %.0f min)" % (
        state["ok"], len(rows), state["failed"], (time.time() - state["t0"]) / 60))


_tried = set()                 # papers already attempted in this run (a later pass skips them)


async def fetch_all(lib, cands, target, lanes=2, log=say, by="score"):
    """Fetch the full text of the candidates until the library holds `target` papers: two at a time
    (one request per host every PAUSE seconds at most), best first or, with by="date", newest first."""
    order = sorted(cands, key=newest, reverse=True) if by == "date" else sorted(cands, key=lambda m: -(m.get("score") or 0))
    order = [m for m in order if not lib.has(m["arxiv_id"]) and m["arxiv_id"] not in _tried]
    state = {"i": 0, "ok": 0, "fail": 0, "t0": time.time()}
    if order:
        say("  to fetch: %d papers%s" % (len(order), ", newest %s first" % order[0]["published"] if by == "date" else ""))

    async def worker():
        while state["i"] < len(order) and lib.stats()["papers"] < target:
            m = order[state["i"]]
            state["i"] += 1
            _tried.add(m["arxiv_id"])
            page = await fulltext(m)
            if page is None:
                state["fail"] += 1
                continue
            try:
                lib.put(m, page, seed=0, score=m.get("score", 0), src=m.get("src", "query"))
                state["ok"] += 1
            except Exception as e:
                log("  could not store %s: %s" % (m["arxiv_id"], e))
            if (state["ok"] + state["fail"]) % 100 == 0:
                log("  full texts: %d stored, %d unavailable, %d/%d tried (down to %s), %.0f min" % (
                    state["ok"], state["fail"], state["i"], len(order), m.get("published"), (time.time() - state["t0"]) / 60))

    await asyncio.gather(*[worker() for _ in range(lanes)])
    log("  full texts: %d stored, %d unavailable, of %d tried (%.0f min)" % (
        state["ok"], state["fail"], state["i"], (time.time() - state["t0"]) / 60))


async def warm(problem_id, max_papers, cites, use_llm):
    lib = Library.open(problem_id, create=True)
    text = open(os.path.join(ROOT, "problems", problem_id + ".prompt.txt"), encoding="utf-8").read()
    terms = problem_terms(text)
    queries = (llm_queries(text) if use_llm else []) + terms[:8] + ["%s %s" % (a, b) for i, a in enumerate(terms[:6]) for b in terms[i + 1:6]]
    queries = list(dict.fromkeys(queries))
    print("problem terms: %s\n%d queries" % (terms, len(queries)), flush=True)
    found = {}
    for i, q in enumerate(queries):
        got = await arxiv_search(q, 40)
        for rank, m in enumerate(got):
            f = found.setdefault(m["arxiv_id"], dict(m, score=0.0, hits=0, best=999, queries=[]))
            f["score"] += 1.0 / (1 + rank / 25.0)
            f["hits"] += 1
            f["best"] = min(f["best"], rank)
            f["queries"].append(q)
        if i % 8 == 0:
            print("  query %d/%d: %r -> %d papers (total %d distinct)" % (i + 1, len(queries), q, len(got), len(found)), flush=True)
    ranked = sorted(found.values(), key=lambda m: (-m["hits"], m["best"]))
    with open(os.path.join(os.path.dirname(lib.path), "queries.json"), "w", encoding="utf-8") as f:
        json.dump({"terms": terms, "queries": queries,
                   "ranked": [[m["arxiv_id"], m["hits"], m["best"], m["queries"][:4]] for m in ranked[:max_papers + cites]]},
                  f, ensure_ascii=False, indent=1)
    print("distinct papers: %d; fetching full text for the top %d" % (len(ranked), min(max_papers, len(ranked))), flush=True)
    for m in ranked:
        m.setdefault("src", "query")
    await fetch_all(lib, ranked[:max_papers], max_papers, log=say)
    if cites:
        linked = []
        for m in ranked[:15]:
            row = lib.db.execute("SELECT url FROM papers WHERE arxiv_id=?", (m["arxiv_id"],)).fetchone()
            page = lib.page(row[0]) if row else None
            if page is None:
                continue
            for href in page.links.values():
                aid, _ = arxiv_id_of(href)
                if aid and aid not in found and aid not in linked and not lib.has(aid):
                    linked.append(aid)
        print("arXiv papers linked from the top ones, not yet in the library: %d" % len(linked), flush=True)
        cands = []
        for i in range(0, min(cites, len(linked)), 50):
            try:
                await pace_arxiv()
                r = await tb._get(ARXIV_API, params={"id_list": ",".join(linked[i:i + 50]), "max_results": 50}, timeout=60)
                entries = parse_entries(r.text)
            except Exception:
                entries = []
            for meta in entries:
                meta["score"] = 5.0
                meta["src"] = "cited"
            cands += entries
        await fetch_all(lib, cands, lib.stats()["papers"] + cites, log=say)
    print("done:", json.dumps(lib.stats()), flush=True)


def newest(m):
    """Sort key: the paper's first submission, newest first (a paper of unknown date comes last)."""
    return m.get("published") or ""


async def dated_phrase(q, n):
    """The newest papers whose title or abstract holds the query word for word: the search box's
    exact phrase, newest submission first. (A keyword search merely sorted by date returns the
    newest papers that contain the words anywhere, which for the newest ones is nearly random.)
    Returns the papers and which form of the query matched: "phrase", "words" or "none"."""
    plain = " ".join(q.replace("'", "").split())
    tokens = re.findall(r"[^\W_]+", plain)
    words = [w for w in tokens if w.lower() not in STOPWORDS]
    phrases = [p for p in dict.fromkeys((plain, " ".join(words))) if len(p.split()) > 1 or len(tokens) == 1]
    forms = [("phrase", '(ti:"%s" OR abs:"%s")' % (p, p)) for p in phrases]
    # no paper has the whole phrase: every word in title or abstract ("non-polygonal" is not a word
    # the search box knows, "non" and "polygonal" are)
    long = [w for w in words if len(w) > 1]
    if len(long) > 1 or len(words) > 1:
        forms.append(("words", " AND ".join("(ti:%s OR abs:%s)" % (w, w) for w in (long if len(long) > 1 else words))))
    for kind, form in forms:
        got = []
        for start in range(0, n, 100):
            page = await api_query("%s AND cat:math.*" % form, start, min(100, n - start), sort="submittedDate")
            got += page
            if len(page) < 100:
                break
        if got:
            return got, kind
    return [], "none"


async def grow(problem_id, target, per_query, n_authors, use_llm):
    """Widen the library towards `target` papers, the newest first: the newest papers whose title or
    abstract holds a topic query word for word; if that is not enough, the newest among the papers
    the queries rank as relevant, the newest papers of the authors that recur among them, and the
    arXiv papers the stored ones link to."""
    lib = Library.open(problem_id, create=True)
    say("library now: %s" % json.dumps(lib.stats()))
    text = open(os.path.join(ROOT, "problems", problem_id + ".prompt.txt"), encoding="utf-8").read()
    terms = problem_terms(text)
    saved = os.path.join(os.path.dirname(lib.path), "queries.grow.json")
    old = json.load(open(saved, encoding="utf-8")) if os.path.isfile(saved) else {}
    queries = old.get("queries") or (llm_queries(text, ASK_BROAD, 70) if use_llm else []) + terms[:8]   # the same ones on a restart
    queries = list(dict.fromkeys(queries))
    say("%d queries; fetching papers up to %d, the newest first" % (len(queries), target))

    # 1. the newest papers whose title or abstract holds a topic query word for word
    pool = {}
    for i, q in enumerate(queries):
        got, kind = await dated_phrase(q, per_query)
        for m in got:
            f = pool.setdefault(m["arxiv_id"], dict(m, score=0.0, hits=0, queries=[], src="phrase"))
            f["hits"] += 1
            f["score"] = float(f["hits"])
            f["queries"].append(q)
        if i % 10 == 0 or i == len(queries) - 1:
            say("  phrase query %d/%d: %r -> %d papers, %s (%d distinct so far, %.0f min)" % (
                i + 1, len(queries), q, len(got), kind, len(pool), (time.time() - T0) / 60))
    tier1 = sorted(pool.values(), key=newest, reverse=True)
    with open(os.path.join(os.path.dirname(lib.path), "queries.dated.json"), "w", encoding="utf-8") as f:
        json.dump({"queries": queries, "per_query": per_query,
                   "papers": [[m["arxiv_id"], m["published"], m["hits"], m["title"], m["queries"][:4]] for m in tier1]},
                  f, ensure_ascii=False, indent=1)
    if tier1:
        say("with a topic phrase in title or abstract: %d papers (%s to %s)" % (
            len(tier1), tier1[-1]["published"], tier1[0]["published"]))
    await fetch_all(lib, tier1, target, by="date")

    # 2. not enough: the newest among the papers the queries rank as relevant
    found = {}
    if lib.stats()["papers"] < target:
        for i, q in enumerate(queries):
            got = await arxiv_search(q, per_query)
            for rank, m in enumerate(got):
                f = found.setdefault(m["arxiv_id"], dict(m, score=0.0, hits=0, queries=[], src=""))
                f["score"] += 1.0 / (1 + rank / 25.0)
                f["hits"] += 1
                if not f["src"]:
                    f["src"] = "query"
                f["queries"].append(q)
            if i % 20 == 0 or i == len(queries) - 1:
                say("  relevance query %d/%d: %r -> %d papers (%d distinct so far, %.0f min)" % (
                    i + 1, len(queries), q, len(got), len(found), (time.time() - T0) / 60))
        await fetch_all(lib, list(found.values()), target, by="date")

    # 3. not enough: the newest papers of the authors that recur among the candidates
    counts = collections.Counter()
    for m in sorted(found.values() if found else pool.values(), key=lambda m: -(m.get("score") or 0))[:200]:
        for a in (m.get("authors") or "").split("; "):
            if a:
                counts[a.strip()] += 1
    if lib.stats()["papers"] < target and n_authors:
        say("most frequent authors: %s" % ", ".join("%s (%d)" % kv for kv in counts.most_common(n_authors)))
        extra = []
        for name, _ in counts.most_common(n_authors):
            parts = name.split()
            if len(parts) < 2:
                continue
            au = "%s %s" % (parts[-1], " ".join(parts[:-1]))          # the API wants "Last First"
            extra += [dict(m, score=0.8, src="author: " + name)
                      for m in await api_query('(au:"%s") AND cat:math.*' % au, 0, 60, sort="submittedDate")]
        await fetch_all(lib, extra, target, by="date")

    # 4. not enough: the arXiv papers the stored ones link to
    if lib.stats()["papers"] < target:
        linked = {}
        for (aid,) in lib.db.execute("SELECT arxiv_id FROM papers ORDER BY score DESC LIMIT 600").fetchall():
            row = lib.db.execute("SELECT url FROM papers WHERE arxiv_id=?", (aid,)).fetchone()
            page = lib.page(row[0]) if row else None
            if page is None:
                continue
            for href in page.links.values():
                other, _ = arxiv_id_of(href)
                if other and other != aid and other not in linked:
                    linked[other] = aid
        say("arXiv papers linked from the stored ones: %d" % len(linked))
        ids = list(linked)
        cands = []
        for i in range(0, len(ids), 50):
            try:
                await pace_arxiv()
                r = await tb._get(ARXIV_API, params={"id_list": ",".join(ids[i:i + 50]), "max_results": 50}, timeout=60)
                entries = parse_entries(r.text)
            except Exception:
                entries = []
            cands += [dict(m, score=0.5, src="linked from " + linked[m["arxiv_id"]]) for m in entries]
        await fetch_all(lib, cands, target, by="date")

    # last: pages stored in an older format, taken again from arXiv's own HTML of the latest version
    await refresh(lib, log=say)
    say("done: %s" % json.dumps(lib.stats()))


T0 = time.time()


def main():
    global T0
    T0 = time.time()
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["warm", "grow", "refresh", "search", "stats", "reindex"])
    ap.add_argument("--problem", default="HYM001")
    ap.add_argument("--max", type=int, default=300)
    ap.add_argument("--cites", type=int, default=0)
    ap.add_argument("--target", type=int, default=4000)
    ap.add_argument("--per-query", type=int, default=150)
    ap.add_argument("--authors", type=int, default=12)
    ap.add_argument("--no-llm", action="store_true")
    ap.add_argument("query", nargs="?")
    a = ap.parse_args()
    if a.cmd == "warm":
        asyncio.run(warm(a.problem, a.max, a.cites, not a.no_llm))
        return
    if a.cmd == "grow":
        asyncio.run(grow(a.problem, a.target, a.per_query, a.authors, not a.no_llm))
        return
    if a.cmd == "refresh":
        lib = Library.open(a.problem, create=True)
        asyncio.run(refresh(lib))
        print(json.dumps(lib.stats()))
        return
    lib = Library.open(a.problem)
    if lib is None:
        raise SystemExit("no library for %s yet" % a.problem)
    if a.cmd == "stats":
        print(json.dumps(lib.stats()))
        print("by source:", lib.db.execute("SELECT CASE WHEN src LIKE 'author:%' THEN 'author' WHEN src LIKE 'linked%' THEN 'linked' WHEN src LIKE 'cited%' THEN 'cited' ELSE 'query' END k, count(*) FROM papers GROUP BY k").fetchall())
        print("top papers:", lib.db.execute("SELECT arxiv_id, title, n_chars FROM papers ORDER BY score DESC, n_chars DESC LIMIT 12").fetchall())
        return
    if a.cmd == "reindex":
        lib.reindex()
        print("reindexed:", json.dumps(lib.stats()))
        return
    for hit in lib.search(a.query, 8):
        print("-", hit["title"][:80], "|", hit["url"], "\n   ", hit["snippet"][:300])


if __name__ == "__main__":
    main()

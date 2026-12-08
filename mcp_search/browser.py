# -*- coding: utf-8 -*-
"""Web tools: search / open / find / visit.

The model-facing format mirrors the browser tool Hy4 used (gpt-oss "simple browser" style):
80-column pages with `L<n>:` line numbers, `**viewing lines [a - b] of N**` headers and
`【id†text†domain】` links.

Search is keyless here. The general-purpose engines are not usable from this network without a
browser (Google, DuckDuckGo, Startpage and the like answer bots with a challenge, and Bing serves
unrelated pages), so the backends are scholarly and site APIs: OpenAlex, Crossref, arXiv, OEIS,
StackExchange, zbMATH and Wikipedia. A page is fetched through the local proxy when it is running
and directly otherwise.
"""
import asyncio
import base64
import html as htmlmod
import io
import random
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import time
import warnings
import xml.etree.ElementTree as ET
from urllib.parse import parse_qs, quote, unquote, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup, MarkupResemblesLocatorWarning

try:
    import html2text
except ImportError:                        # only needed for the plain-text conversion of a page
    html2text = None

warnings.filterwarnings("ignore", category=MarkupResemblesLocatorWarning)   # abstracts are sometimes a bare URL

PROXY = os.environ.get("HY4_PROXY", "http://127.0.0.1:7897").strip()
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/126.0.0.0 Safari/537.36")
DESCRIPTIVE_UA = "hy4-repro/0.1 (research-agent reproduction; contact: hy4-repro@example.com)"
MAILTO = "hy4-repro@example.com"
LINK_RE = re.compile(r"【\d+†([^†】]+)(?:†[^†】]+)?】")
MD_LINK_RE = re.compile(r"!?\[([^\]]*)\]\((https?://[^)\s]+)(?:\s+\"[^\"]*\")?\)")
MAX_LINES = 5000
STOP = {"the", "and", "for", "with", "from", "that", "this", "of", "in", "on", "a", "an", "to", "is", "are",
        "theorem", "proof", "paper", "formula", "about", "com", "www", "org", "pdf", "http", "https", "site",
        "pages", "page", "volume", "journal", "arxiv", "integers"}


class ToolError(Exception):
    pass


def wrap_lines(text, width=80):
    out = []
    for line in text.split("\n"):
        if line:
            out.extend(textwrap.wrap(line, width=width, replace_whitespace=False, drop_whitespace=False))
        else:
            out.append("")
    return out


def strip_links(text):
    return LINK_RE.sub(lambda m: m.group(1), text)


def domain_of(url):
    try:
        return urlparse(url).netloc or ""
    except Exception:
        return ""


class Page:
    def __init__(self, url, title, text, links=None, kind=None, max_lines=None):
        self.url = url
        self.title = title or url
        self.pid = 0                # the page id shown as `[n]`; assigned by BrowserState.add
        self.lines = wrap_lines(text)[:max_lines or MAX_LINES]
        self.links = links or {}
        self.kind = kind            # "search" / "find": pages made by the tool itself
        self.total_override = None  # last line index the reference saw (page may be longer)
        self.cache_entry = None     # the page_cache v2 entry this page was replayed from
        self._tok = None
        self._plain = None
        self._sq = None

    @property
    def text(self):
        """The page as displayed, line by line (without the line numbers)."""
        return "\n".join(self.lines)

    def tok(self):
        """Token count of each displayed line, for the per-view budget.

        The reference's windows are ~197 lines of an ar5iv paper; counting the `L<n>: ` prefix
        (about 3-4 tokens per line) halves that, so only the text is counted, as the reference did.
        """
        if self._tok is None:
            enc = _encoding()
            self._tok = [len(enc.encode(line)) for line in self.lines]
        return self._tok

    def plain(self):
        """Lower-cased text without the link decoration: what `find` and phrase search look at."""
        if self._plain is None:
            self._plain = "\n".join(strip_links(l) for l in self.lines).lower()
        return self._plain

    def squashed(self):
        if self._sq is None:
            self._sq = _squash(strip_links(self.plain()))
        return self._sq


class BrowserState:
    """The pages of one long-lived MCP session.

    In the original multi-track harness every track had its own BrowserState, so a cursor was a stack index.  A real
    MCP server has one process shared by the main agent and all subagents, so stack indices would
    collide: the main agent's page 3 and a subagent's page 3 would be different pages.  Pages get a
    global, monotonically increasing id instead; the model sees it as `[n]` and passes it back as
    `cursor`.
    """

    def __init__(self):
        self.stack = []
        self.by_id = {}
        self.next_id = 1
        self.cur = -1
        self.meta = {}         # url key -> what the search engine showed for that page

    def add(self, page):
        page.pid = self.next_id
        self.next_id += 1
        self.stack.append(page)
        self.by_id[page.pid] = page
        self.cur = page.pid
        # The stack would grow without bound; a session can run for hours, so keep the last 400
        # pages.  Dropping old ones only makes a very old cursor invalid, which the model can
        # recover from by searching again.
        if len(self.stack) > 400:
            old = self.stack.pop(0)
            self.by_id.pop(old.pid, None)
        return page.pid

    @property
    def cursor(self):
        return self.cur

    def get(self, cursor):
        if not self.stack:
            raise ToolError("No pages to access!")
        if cursor is None or cursor == -1:
            return self.by_id[self.cur]
        try:
            return self.by_id[int(cursor)]
        except (KeyError, ValueError):
            ids = sorted(self.by_id)
            raise ToolError("Error: Cursor `%s` is out of range. Available cursor indices: %s." % (
                cursor, "[%d - %d]" % (ids[0], ids[-1]) if ids else "[]"))


VIEW_TOKENS = 1024            # the gpt-oss browser shows at most this many tokens per view
_enc = None


def _encoding():
    global _enc
    if _enc is None:
        import tiktoken
        _enc = tiktoken.get_encoding("o200k_base")
    return _enc


def _end_loc(lines, loc, num_lines, tok):
    """Last line to show: an explicit num_lines, otherwise as many lines as fit in VIEW_TOKENS
    tokens (keeping the line that crosses the limit), as the gpt-oss browser does."""
    total = len(lines)
    if num_lines is not None and num_lines > 0:
        return min(loc + int(num_lines), total)
    used, e = 0, loc
    while e < total:
        used += tok[e] + 1
        e += 1
        if used > VIEW_TOKENS:
            break
    return e


def render(page, cursor, loc, num_lines, max_chars=None):
    lines = page.lines
    total = len(lines)
    last = page.total_override if page.total_override is not None else total - 1
    if total == 0:
        end = 0
        body = ""
    else:
        if loc > last:
            raise ToolError("Invalid location parameter: `%d`. Cannot exceed page maximum of %d." % (loc, last))
        end = _end_loc(lines, loc, num_lines, page.tok())
        body = "\n".join("L%d: %s" % (i, lines[i]) for i in range(loc, min(end, total)))
        if max_chars and len(body) > max_chars:
            e = loc
            while e < end and len("\n".join("L%d: %s" % (i, lines[i]) for i in range(loc, e + 1))) <= max_chars:
                e += 1
            end = max(e, loc + 1)
            body = "\n".join("L%d: %s" % (i, lines[i]) for i in range(loc, min(end, total)))
    header = "[%d] %s%s\n**viewing lines [%d - %d] of %d**\n\n" % (
        cursor, page.title, " (%s)" % page.url if page.url else "", loc, end - 1, last)
    return header + body


def render_window(page, cursor, window):
    """A window exactly as the reference saw it: same loc, same lines, same `of N`."""
    loc = int(window.get("loc") or 0)
    lines = window.get("lines") or []
    last = window.get("total")
    if last is None:
        last = page.total_override if page.total_override is not None else loc + len(lines) - 1
    body = "\n".join("L%d: %s" % (loc + i, line) for i, line in enumerate(lines))
    header = "[%d] %s%s\n**viewing lines [%d - %d] of %d**\n\n" % (
        cursor, page.title, " (%s)" % page.url if page.url else "", loc, loc + len(lines) - 1, last)
    return header + body


# ---------------------------------------------------------------- page fetching
# Foreign sites need the local proxy, but it is not always running (it went away mid-run once and
# took every request with it). So: through the proxy while it answers, direct otherwise, and a
# proxy that dies mid-request is retried directly. Direct clients never read the system proxy.
_proxy_state = {"ok": None, "t": 0.0}
_proxy_lock = asyncio.Lock()
PROXY_TTL = 60.0


async def proxy_alive():
    """Is the configured proxy up right now? Cached for a minute; no probe when disabled."""
    if not PROXY:
        return False
    if _proxy_state["ok"] is not None and time.time() - _proxy_state["t"] < PROXY_TTL:
        return _proxy_state["ok"]
    async with _proxy_lock:
        if _proxy_state["ok"] is not None and time.time() - _proxy_state["t"] < PROXY_TTL:
            return _proxy_state["ok"]
        ok = False
        try:
            async with httpx.AsyncClient(proxy=PROXY, timeout=6.0, trust_env=False) as client:
                r = await client.get("http://cp.cloudflare.com/generate_204")
                ok = r.status_code in (200, 204)
        except Exception:
            ok = False
        _proxy_state.update(ok=ok, t=time.time())
        return ok


# Hosts that answer directly from this network and only lose reliability through a proxy hop.
DIRECT_HOSTS = ("api.crossref.org", "api.openalex.org", "export.arxiv.org", "arxiv.org", "oeis.org",
                "api.zbmath.org", "api.stackexchange.com", "api.datacite.org", "zenodo.org")


async def _get(url, accept="*/*", timeout=30.0, params=None):
    host = urlparse(url).netloc.lower()
    ua = DESCRIPTIVE_UA if host.endswith("wikipedia.org") else UA
    headers = {"User-Agent": ua, "Accept-Language": "en-US,en;q=0.9", "Accept": accept}

    async def once(proxy):
        async with httpx.AsyncClient(proxy=proxy, timeout=timeout, follow_redirects=True,
                                     headers=headers, trust_env=False) as client:
            return await client.get(url, params=params)

    if not PROXY:
        order = [None]
    elif host.endswith(DIRECT_HOSTS):
        order = [None, PROXY]                      # direct first, the proxy as the way out
    else:
        order = [PROXY, None] if await proxy_alive() else [None]
    last = None
    for i, proxy in enumerate(order):
        try:
            return await once(proxy)
        except httpx.TransportError as e:
            last = e
            if proxy:
                _proxy_state.update(ok=False, t=time.time())   # the proxy let us down
            elif i + 1 < len(order) and not await proxy_alive():
                break
    raise last


LATEX_SYMBOLS = ((r"\geqslant", "≥"), (r"\leqslant", "≤"), (r"\geq", "≥"), (r"\leq", "≤"), (r"\ge", "≥"), (r"\le", "≤"),
                 (r"\neq", "≠"), (r"\ne", "≠"), (r"\times", "×"), (r"\cdot", "·"), (r"\infty", "∞"), (r"\lfloor", "⌊"),
                 (r"\rfloor", "⌋"), (r"\lceil", "⌈"), (r"\rceil", "⌉"), (r"\to", "→"), (r"\in", "∈"), (r"\sum", "Σ"),
                 (r"\longrightarrow", "→"), (r"\rightarrow", "→"), (r"\longleftarrow", "←"), (r"\leftarrow", "←"),
                 (r"\Rightarrow", "⇒"), (r"\Leftarrow", "⇐"), (r"\leftrightarrow", "↔"), (r"\int", "∫"), (r"\prod", "∏"),
                 (r"\langle", "⟨"), (r"\rangle", "⟩"), (r"\partial", "∂"), (r"\nabla", "∇"), (r"\approx", "≈"), (r"\equiv", "≡"),
                 (r"\subseteq", "⊆"), (r"\subset", "⊂"), (r"\supseteq", "⊇"), (r"\supset", "⊃"), (r"\cup", "∪"), (r"\cap", "∩"),
                 (r"\emptyset", "∅"), (r"\forall", "∀"), (r"\exists", "∃"), (r"\mid", "|"), (r"\setminus", "\\"), (r"\sqrt", "√"),
                 (r"\infty", "∞"), (r"\alpha", "α"), (r"\beta", "β"), (r"\gamma", "γ"), (r"\delta", "δ"), (r"\epsilon", "ε"),
                 (r"\varepsilon", "ε"), (r"\zeta", "ζ"), (r"\eta", "η"), (r"\theta", "θ"), (r"\kappa", "κ"), (r"\lambda", "λ"),
                 (r"\mu", "μ"), (r"\nu", "ν"), (r"\xi", "ξ"), (r"\rho", "ρ"), (r"\sigma", "σ"), (r"\tau", "τ"), (r"\phi", "φ"),
                 (r"\varphi", "φ"), (r"\chi", "χ"), (r"\psi", "ψ"), (r"\omega", "ω"), (r"\Gamma", "Γ"), (r"\Delta", "Δ"),
                 (r"\Theta", "Θ"), (r"\Lambda", "Λ"), (r"\Xi", "Ξ"), (r"\Pi", "Π"), (r"\Sigma", "Σ"), (r"\Phi", "Φ"),
                 (r"\Psi", "Ψ"), (r"\Omega", "Ω"), (r"\ldots", "…"), (r"\cdots", "⋯"), (r"\prime", "′"),
                 (r"\left", ""), (r"\right", ""), (r"\mathbb", ""), (r"\mathcal", ""), (r"\mathrm", ""), (r"\mathbf", ""),
                 (r"\qquad", ""), (r"\quad", ""), (r"\displaystyle", ""), (r"\text", ""), (r"\operatorname", ""),
                 (r"\,", ""), (r"\;", ""), (r"\!", ""), (r"\ ", ""), (r"\{", "{"), (r"\}", "}"), (r"\|", "|"))


def _latex_symbols(s):
    """Replace LaTeX spellings of symbols, longest name first: `\\left` must not become `≤ft`."""
    for a, b in sorted(LATEX_SYMBOLS, key=lambda kv: -len(kv[0])):
        s = s.replace(a, b)
    return s


def _squash(s):
    """For phrase search across a page: case, whitespace, math delimiters, LaTeX spellings of
    symbols (the same formula appears as `\\geq` in arXiv's HTML and as ≥ in its PDF) are ignored."""
    for a, b in (("\u2010", "-"), ("\u2011", "-"), ("\u2212", "-"), ("\u2013", "-")):
        s = s.replace(a, b)
    return re.sub(r"[\s$\\]+", "", _latex_symbols(s)).lower()


def _html_to_page(url, html, max_lines=None):
    """HTML -> the page a model reads, in the spirit of the gpt-oss browser: links become
    【id†text(†domain)】 markers, images become placeholders and the rest is plain text. Inline
    formulas keep their LaTeX source (the `alttext` arXiv puts on every <math> element)."""
    html = html.replace("\u3010", "\u3016").replace("\u3011", "\u3017").replace("\u200b", "")
    soup = BeautifulSoup(html, "html.parser")
    title = " ".join(soup.title.get_text(" ", strip=True).split()) if soup.title else ""
    for tag in soup(["script", "style", "noscript", "svg", "template", "iframe"]):
        tag.decompose()
    if soup.head:
        soup.head.decompose()
    # arXiv's and ar5iv's HTML: the paper itself, without the site header, the table of contents
    # and the hidden "report an issue" form that come before it
    paper = soup.select_one(".ltx_page_content")
    if paper is not None and len(paper.get_text(strip=True)) > 2000:
        soup = paper
    here = domain_of(url)
    links, seen, n_img = {}, {}, 0
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        text = " ".join(a.get_text(" ", strip=True).split()).replace("\u2020", "\u2021")
        if href.startswith(("mailto:", "javascript:")):
            continue
        if href.startswith("#") or not text:       # an in-page anchor, or an image with no label
            a.replace_with(text)
            continue
        try:
            full = urljoin(url, href)
        except Exception:
            a.replace_with(text)
            continue
        if not full.startswith(("http://", "https://")):
            a.replace_with(text)
            continue
        if full not in seen:
            seen[full] = str(len(seen))
            links[seen[full]] = full
        a.replace_with("【%s†%s%s】" % (seen[full], text, "" if domain_of(full) == here else "\u2020" + domain_of(full)))
    for img in soup.find_all("img"):
        name = " ".join((img.get("alt") or img.get("title") or "").split())
        img.replace_with("[Image %d%s]" % (n_img, ": " + name if name else ""))
        n_img += 1
    for m in soup.find_all("math"):
        alt = " ".join((m.get("alttext") or "").split())
        m.replace_with(" %s " % alt if alt else " ")
    for sup in soup.find_all("sup"):
        sup.replace_with("^{%s}" % sup.get_text(strip=True))
    for sub in soup.find_all("sub"):
        sub.replace_with("_{%s}" % sub.get_text(strip=True))
    if html2text is not None:
        h = html2text.HTML2Text()
        h.ignore_links = h.ignore_images = h.ignore_tables = h.ignore_emphasis = h.ignore_anchors = True
        h.body_width = 0
        h.unicode_snob = True
        text = h.handle(str(soup))
    else:
        text = soup.get_text("\n")
    text = "\n".join(line.rstrip() for line in text.split("\n") if line.strip())
    text = re.sub(r"(?m)^#{1,6}\s+", "", text)              # section titles need no markdown marks
    return Page(url=url, title=title, text=re.sub(r"\n{2,}", "\n\n", text).strip(), links=links, max_lines=max_lines)


def _pdf_to_page(url, body, max_lines=None):
    """A PDF's text: from pdftotext when it is installed (it keeps more of a paper than pypdf, and
    does not break the lines twice), otherwise from pypdf."""
    parts, title = [], ""
    if shutil.which("pdftotext"):
        fd, path = tempfile.mkstemp(suffix=".pdf")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(body)
            p = subprocess.run(["pdftotext", "-enc", "UTF-8", "-l", "80", path, "-"], capture_output=True, timeout=180)
            if p.returncode == 0 and len(p.stdout) > 2000:
                parts = [p.stdout.decode("utf-8", "replace")]
        except Exception:
            parts = []
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
    if not parts:
        import pypdf
        reader = pypdf.PdfReader(io.BytesIO(body))
        for page in reader.pages[:80]:
            try:
                parts.append(page.extract_text() or "")
            except Exception:
                parts.append("")
        meta = reader.metadata or {}
        title = str(getattr(meta, "title", "") or "").strip()
    text = re.sub(r"\n{2,}", "\n\n", "\n".join(parts).replace("\r\n", "\n").replace("\r", "\n"))
    if not title:                       # arXiv's PDFs carry no title in their metadata: the first line is it
        title = next((l.strip() for l in text.split("\n") if l.strip()), "")
    return Page(url=url, title=title[:200], text=text, max_lines=max_lines)


def _markdown_to_page(url, md):
    lines = md.split("\n")
    title = ""
    i = 0
    # Jina prepends "Title:", "URL Source:", ... (blank-line separated) before "Markdown Content:".
    while i < len(lines) and i < 20:
        s = lines[i].strip()
        if s.startswith("Title:"):
            title = s[6:].strip()
        if s.startswith("Markdown Content:"):
            i += 1
            break
        i += 1
    body = "\n".join(lines[i:])
    links = {}

    def repl(m):
        text, href = m.group(1), m.group(2)
        lid = str(len(links))
        links[lid] = href
        return "【%s†%s†%s】" % (lid, text or domain_of(href), domain_of(href))

    body = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", body)
    body = MD_LINK_RE.sub(repl, body)
    out = []
    in_fence = False
    for line in body.split("\n"):
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence:
            line = re.sub(r"^\s{0,3}#{1,6}\s*", "", line)
            line = line.replace("**", "").replace("`", "")
        line = re.sub(r"[ \t]+", " ", line).strip()
        if line:
            out.append(line)
    return Page(url=url, title=title, text="\n".join(out), links=links)


async def _jina(url):
    if not await proxy_alive():
        raise ToolError("Failed to fetch URL %s: the reader proxy is unreachable" % url)
    try:
        r = await _get("https://r.jina.ai/" + url, accept="text/plain", timeout=60.0)
    except Exception as e:
        raise ToolError("Failed to fetch URL %s: %s" % (url, type(e).__name__))
    if r.status_code >= 400:
        raise ToolError("Failed to fetch URL %s: %s - %s" % (url, r.status_code, r.text[:300].replace("\n", " ")))
    return _markdown_to_page(url, r.text)


BLOCKED_MARKERS = ("just a moment", "attention required", "verify you are human", "verify that you are not a robot",
                   "access to this page has been denied", "enable javascript and cookies to continue",
                   "unusual traffic", "performing a security check", "request blocked")


def _blocked(page):
    head = " ".join((page.title + " " + " ".join(page.lines[:12])).lower()).strip()
    return any(m in head for m in BLOCKED_MARKERS)


async def fetch_page(ctx, url):
    """Fetch a URL and build a Page (cached per run; the problem's library serves it offline when
    it holds the page)."""
    if url in ctx.fetch_cache:
        return ctx.fetch_cache[url]
    lib = getattr(ctx, "library", None)
    if lib is not None and not url.startswith("view-source:"):
        stored = lib.page(url)
        if stored is not None:
            ctx.fetch_cache[url] = stored
            return stored
    view_source = url.startswith("view-source:")
    target = url[len("view-source:"):] if view_source else url
    page = None
    err = None
    try:
        r = await _get(target)
        if r.status_code >= 400:
            raise ToolError("Failed to fetch URL %s: %s" % (target, r.status_code))
        ct = r.headers.get("content-type", "")
        body = r.content
        if view_source:
            page = Page(url=url, title="", text=r.text)
        elif "pdf" in ct.lower() or body[:5] == b"%PDF-":
            try:
                page = _pdf_to_page(url, body)
            except Exception:
                page = None
        elif "json" in ct.lower() or "xml" in ct.lower():
            page = Page(url=url, title="", text=r.text)
        else:
            try:
                page = _html_to_page(url, r.text)
            except Exception:
                page = None
            if page is not None and (len(page.lines) < 8 or _blocked(page)):
                page = None
    except ToolError as e:
        err = str(e)
    except Exception:
        pass
    if page is None:
        # Direct fetch failed or was blocked (403 / captcha / JS-only page): go through Jina Reader.
        try:
            via_jina = await _jina(url)
            if len(via_jina.lines) >= 8 and not _blocked(via_jina):
                page = via_jina
        except ToolError:
            pass
    if page is None:
        page = await _record_page(url)
    if page is None:
        raise ToolError(err or "Failed to fetch URL %s" % url)
    ctx.fetch_cache[url] = page
    if re.match(r"https?://(www\.)?arxiv\.org/abs/", url):
        await _prefetch_arxiv_fulltext(ctx, page)
    return page


# ---------------------------------------------------------------- search backends
def _sig(query):
    toks = re.findall(r"[A-Za-z][A-Za-z\-]{3,}", (query or "").lower())
    return [t for t in toks if t not in STOP]


def _needed(n):
    """How many of the query's words a result must contain to be kept. The bar is stricter for
    short queries (where noise is obvious) and looser for long natural-language queries."""
    if n <= 2:
        return 1
    if n <= 4:
        return 2
    return -(-4 * n // 10)


def _norm(s):
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def _stem(w):
    """A crude stem, enough to match 'pyramidal' with 'pyramid' or 'conjectures' with 'conjecture'."""
    for suf in ("ically", "ally", "ing", "ies", "ied", "ed", "ic", "al", "es", "s", "e"):
        if w.endswith(suf) and len(w) - len(suf) >= 4:
            return w[:-3] + "y" if suf in ("ies", "ied") else w[:-len(suf)]
    return w


def _score(query, text):
    """How many of the query's words occur in the text: as a whole word (stemmed), or glued to
    its neighbours as in 'non-pyramidal' or 'Lambek-Moser'."""
    toks = _sig(query)
    low = _norm(text)
    stems = " %s " % " ".join(_stem(w) for w in re.findall(r"[a-z][a-z]+", (text or "").lower()))
    return sum(1 for t in toks if _norm(t) in low or (" %s " % _stem(t)) in stems), len(toks)


def _invert(inv):
    if not inv:
        return ""
    pos = {}
    for word, idxs in inv.items():
        for i in idxs[:40]:
            pos[i] = word
    return " ".join(pos[i] for i in sorted(pos)[:220])


def _meta_snippet(authors, year, cited, text, fallback=""):
    head = ("by " + ", ".join(a for a in authors if a)) if authors else ""
    meta = " · ".join(x for x in (head, str(year) if year else "", ("Cited by %s" % cited) if cited else "") if x)
    body = re.sub(r"\s+", " ", text or "").strip()
    if body and meta:
        return meta + " — " + body[:230]
    return (meta or body or fallback)[:260]


_openalex_state = {"off_until": 0.0}


async def _json(client, url, params):
    r = None
    for attempt in (1, 2, 3):              # the scholarly APIs rate-limit in bursts
        r = await client.get(url, params=params)
        if r.status_code != 429 or attempt == 3:
            break
        await asyncio.sleep(1.5 * attempt)
    if r.status_code == 429 and "api.openalex.org" in url:
        # OpenAlex keys are free but we have none: the keyless budget is shared per network and, once
        # used up, stays used up until midnight UTC. Stop asking for a while.
        try:
            wait = float(r.headers.get("retry-after") or 1800)
        except ValueError:
            wait = 1800
        _openalex_state["off_until"] = time.time() + min(max(wait, 300), 7200)
    if r.status_code >= 400:
        raise ToolError("%s %d" % (urlparse(url).netloc, r.status_code))
    return r.json()


def _reduced(query):
    """Quoted phrases plus the most informative words (the longest ones). Agents write long
    bibliographic queries, but the scholarly APIs need every word to match, so a short form is tried too."""
    phrases = re.findall(r'"[^"]+"', query or "")
    inside = " ".join(phrases).lower()
    toks = [t for t in _sig(query) if t not in inside]
    toks = sorted(toks, key=lambda t: -len(t))[:5]
    return " ".join(phrases + toks)


def _short(query):
    """Phrases and the two longest words, as plain words: for backends that AND every term."""
    phrases = [p.strip('"') for p in re.findall(r'"[^"]+"', query or "")]
    inside = _norm(" ".join(phrases))
    words = sorted([t for t in _sig(query) if _norm(t) not in inside], key=lambda t: -len(t))[:2]
    return " ".join(phrases + words)


def _words(query, n):
    """The n most informative words of the query, the quoted phrases excluded."""
    inside = _norm(" ".join(p.strip('"') for p in re.findall(r'"[^"]+"', query or "")))
    return " ".join(sorted([t for t in _sig(query) if _norm(t) not in inside], key=lambda t: -len(t))[:n])


def _head(query, n):
    """The first n significant words of the query: people put an author's name or the subject first."""
    return " ".join(_sig(query)[:n])


async def _openalex(client, query, topn):
    """OpenAlex full-text search. It ANDs every word of the query and ranks long queries poorly,
    so the query is also tried as its quoted phrases and as its opening words."""
    out, seen = [], set()
    phrases = " ".join(re.findall(r'"[^"]+"', query or ""))
    forms = [phrases, query, _head(query, 3), _head(query, 2)] if phrases else [query, _head(query, 3), _head(query, 2), _words(query, 2)]
    forms = list(dict.fromkeys(f.strip() for f in forms if f and f.strip()))

    async def one(q):
        try:
            return await _json(client, "https://api.openalex.org/works",
                               {"search": q, "per-page": min(max(topn, 10), 20), "mailto": MAILTO})
        except Exception:
            return {}
    for d in await asyncio.gather(*[one(q) for q in forms]):
        for w in d.get("results", []):
            loc = w.get("primary_location") or {}
            doi = w.get("doi") or ""
            url = loc.get("landing_page_url") or (doi if doi.startswith("http") else "")
            title = w.get("display_name") or ""
            if not url or not title or url in seen:
                continue
            seen.add(url)
            authors = [((a or {}).get("author") or {}).get("display_name") for a in (w.get("authorships") or [])[:3]]
            abstract = _invert(w.get("abstract_inverted_index"))
            src = ((loc.get("source") or {}).get("display_name")) or ""
            out.append({"title": title, "url": url,
                        "snippet": _meta_snippet(authors, w.get("publication_year"), w.get("cited_by_count"), abstract, src),
                        "text": title + " " + abstract + " " + " ".join(a for a in authors if a) + " " + src, "src": "openalex"})
    return out


async def _crossref(client, query, topn):
    d = await _json(client, "https://api.crossref.org/works",
                    {"query.bibliographic": query, "rows": min(max(topn, 5), 20), "mailto": MAILTO})
    out = []
    for w in d.get("message", {}).get("items", []):
        doi = w.get("DOI") or ""
        url = w.get("URL") or ("https://doi.org/" + doi if doi else "")
        title = " ".join(BeautifulSoup(" ".join(w.get("title") or []), "html.parser").get_text(" ", strip=True).split())
        if not url or not title:
            continue
        authors = ["%s %s" % (a.get("given", ""), a.get("family", "")) for a in (w.get("author") or [])[:3]]
        year = ((w.get("issued") or {}).get("date-parts") or [[None]])[0][0]
        abstract = BeautifulSoup(w.get("abstract") or "", "html.parser").get_text(" ", strip=True)
        src = " ".join(w.get("container-title") or [])
        out.append({"title": title, "url": url,
                    "snippet": _meta_snippet([a.strip() for a in authors], year, w.get("is-referenced-by-count"), abstract, src),
                    "text": title + " " + abstract + " " + src + " " + " ".join(a.strip() for a in authors), "src": "crossref"})
        if len(out) >= topn:
            break
    return out


def _arxiv_query(query):
    """Quoted phrases AND'ed, or the three most informative words. An OR would rank loosely and
    let unrelated papers in, and OpenAlex indexes arXiv anyway."""
    phrases = re.findall(r'"[^"]+"', query or "")
    if phrases:
        return " AND ".join("all:" + p for p in phrases[:3])
    return " AND ".join("all:" + t for t in sorted(_sig(query), key=lambda t: -len(t))[:3])


async def _arxiv(client, query, topn):
    sq = _arxiv_query(query) or "all:" + query
    async with _search_lock:                 # the arXiv API asks for at most one request per 3 seconds
        wait = _arxiv_next[0] - time.time()
        if wait > 0:
            await asyncio.sleep(wait)
        _arxiv_next[0] = time.time() + 3.0
    r = await client.get("http://export.arxiv.org/api/query", params={"search_query": sq, "max_results": min(max(topn, 10), 20),
                                                                     "sortBy": "relevance", "sortOrder": "descending"})
    if r.status_code >= 400:
        raise ToolError("arxiv %d" % r.status_code)
    return _arxiv_entries(r.text, topn)


def _arxiv_entries(xml_text, topn):
    ns = "{http://www.w3.org/2005/Atom}"
    out = []
    try:
        root = ET.fromstring(xml_text)
    except Exception:
        return out
    for e in root.findall(ns + "entry"):
        title = " ".join((e.findtext(ns + "title") or "").split())
        url = (e.findtext(ns + "id") or "").strip()
        if not title or not url or "Error" in title:
            continue
        authors = [" ".join((a.findtext(ns + "name") or "").split()) for a in e.findall(ns + "author")[:3]]
        summary = " ".join((e.findtext(ns + "summary") or "").split())
        year = (e.findtext(ns + "published") or "")[:4]
        out.append({"title": title, "url": url, "snippet": _meta_snippet(authors, year, None, summary),
                    "text": title + " " + summary + " " + " ".join(a for a in authors if a), "src": "arxiv"})
        if len(out) >= topn:
            break
    return out


async def _resolve_ids(client, query):
    """A query that names an arXiv id or a DOI is a lookup: answer it with that record itself,
    the way a web engine puts the named page first."""
    m = re.search(r"\b(10\.\d{4,9}/[^\s\"<>]+)", query or "")
    if m:
        doi = m.group(1).rstrip(".,;)")
        try:
            w = (await _json(client, "https://api.crossref.org/works/" + quote(doi), {}))["message"]
        except Exception:
            return []
        title = " ".join(BeautifulSoup(" ".join(w.get("title") or []), "html.parser").get_text(" ", strip=True).split())
        if not title:
            return []
        authors = ["%s %s" % (a.get("given", ""), a.get("family", "")) for a in (w.get("author") or [])[:3]]
        year = ((w.get("issued") or {}).get("date-parts") or [[None]])[0][0]
        abstract = BeautifulSoup(w.get("abstract") or "", "html.parser").get_text(" ", strip=True)
        src = " ".join(w.get("container-title") or [])
        return [{"title": title, "url": "https://doi.org/" + doi,
                 "snippet": _meta_snippet([a.strip() for a in authors], year, w.get("is-referenced-by-count"), abstract, src),
                 "text": title + " " + abstract + " " + src, "src": "id"}]
    m = re.search(r"\b(\d{4}\.\d{4,5})(?:v\d+)?\b", query or "")
    if m:
        async with _search_lock:
            wait = _arxiv_next[0] - time.time()
            if wait > 0:
                await asyncio.sleep(wait)
            _arxiv_next[0] = time.time() + 3.0
        try:
            r = await client.get("http://export.arxiv.org/api/query", params={"id_list": m.group(1)})
            if r.status_code >= 400:
                return []
        except Exception:
            return []
        for item in _arxiv_entries(r.text, 1):
            item["src"] = "id"
            return [item]
    return []


def _oeis_text(txt):
    """One OEIS entry in the internal text format -> name, formula, comments, references."""
    name, formula = "", ""
    comments, refs = [], []
    for line in (txt or "").split("\n"):
        m = re.match(r"%([A-Z]) A\d{6} (.*)", line)
        if not m:
            continue
        tag, body = m.group(1), m.group(2).strip()
        if tag == "N":
            name = name or body
        elif tag == "F":
            formula = formula or body
        elif tag == "C" and len(comments) < 3:
            comments.append(body)
        elif tag == "H" and len(refs) < 4:
            refs.append(re.sub(r"<[^>]+>", " ", body))
    return name, formula, comments, refs


def _first(v):
    if isinstance(v, (list, tuple)):
        return str(v[0]) if v else ""
    return str(v or "")


async def _oeis(client, query, topn):
    q = (query or "").strip()
    m = re.fullmatch(r"\s*(A\d{6})\s*", q)
    if m:
        # an exact id: the text format carries the name, formula, comments and the references
        anum = m.group(1)
        r = await client.get("https://oeis.org/search", params={"q": "id:" + anum, "fmt": "text"})
        if r.status_code >= 400:
            raise ToolError("oeis %d" % r.status_code)
        name, formula, comments, refs = _oeis_text(r.text)
        if not name:
            return []
        detail = "; ".join(x for x in [("formula: " + formula) if formula else ""] + ["comment: " + c for c in comments[:2]]
                           + ["reference: " + x for x in refs[:3]] if x)
        return [{"title": "%s - OEIS" % anum, "url": "https://oeis.org/" + anum,
                 "snippet": ("OEIS %s: %s" % (anum, name) + ("; " + detail if detail else ""))[:1200],
                 "text": anum + " " + name + " " + formula + " " + " ".join(comments + refs), "src": "oeis"}]
    # The OEIS search finds nothing for a hyphenated word ("non-pyramidal"), so plainer forms
    # of the query are tried until it answers.
    forms = [q]
    if "-" in q:
        forms.append(q.replace("-", " "))
    stripped = re.sub(r"\b(non|not|no)\b-?", " ", q).strip()
    if stripped and stripped != q:
        forms.append(stripped + " complement")
    items = []
    for form in forms:
        r = await client.get("https://oeis.org/search", params={"q": form, "fmt": "json"})
        if r.status_code >= 400:
            raise ToolError("oeis %d" % r.status_code)
        d = r.json()
        if isinstance(d, list) and d:
            items = d
            break
    out = []
    for x in items:
        if not isinstance(x, dict):
            continue
        num = str(x.get("number") or "")
        name = x.get("name") or x.get("description") or ""
        if not num.isdigit() or not name:
            continue
        anum = "A%06d" % int(num)
        data = str(x.get("data") or "")[:70]
        comment = _first(x.get("comment"))
        out.append({"title": "%s - OEIS" % anum,
                    "url": "https://oeis.org/" + anum,
                    "snippet": "OEIS %s: %s%s%s" % (anum, name, ("; data: " + data) if data else "",
                                                    ("; " + comment[:200]) if comment else ""),
                    "text": " ".join([anum, name, data, comment, _first(x.get("formula")),
                                      " ".join(str(a) for a in (x.get("link") or []) if a)]),
                    "src": "oeis"})
        if len(out) >= topn:
            break
    return out


async def _stack(client, query, topn, site):
    d = await _json(client, "https://api.stackexchange.com/2.3/search/advanced",
                    {"order": "desc", "sort": "relevance", "q": query, "site": site, "filter": "withbody",
                     "pagesize": min(max(topn, 5), 15)})
    out = []
    for x in d.get("items", []):
        title = htmlmod.unescape(re.sub(r"<[^>]+>", "", x.get("title") or ""))
        url = x.get("link") or ""
        if not title or not url:
            continue
        body = " ".join((x.get("body") or "").split())
        out.append({"title": title, "url": url, "snippet": _meta_snippet([], None, None, body),
                    "text": title + " " + body, "src": site})
        if len(out) >= topn:
            break
    return out


async def _wikipedia(client, query, topn):
    r = await _get("https://en.wikipedia.org/w/api.php",       # needs the proxy from this network
                   params={"action": "query", "list": "search", "srsearch": query, "format": "json",
                           "srlimit": min(max(topn, 5), 15), "srprop": "snippet"})
    if r.status_code >= 400:
        raise ToolError("wikipedia %d" % r.status_code)
    out = []
    for x in r.json().get("query", {}).get("search", []):
        title = x.get("title") or ""
        if not title:
            continue
        out.append({"title": title + " - Wikipedia",
                    "url": "https://en.wikipedia.org/wiki/" + quote(title.replace(" ", "_")),
                    "snippet": BeautifulSoup(x.get("snippet") or "", "html.parser").get_text(" ", strip=True),
                    "text": title, "src": "wikipedia"})
        if len(out) >= topn:
            break
    return out


async def _zbmath(client, query, topn):
    """zbMATH Open: maths papers and books with the reviewer's summary, good for bibliographic queries.
    It ANDs all the words and answers 404 when nothing matches."""
    try:
        d = await _json(client, "https://api.zbmath.org/v1/document/_search",
                        {"search_string": query, "results_per_page": min(max(topn, 5), 20)})
    except ToolError:
        return []
    out = []
    for w in d.get("result", []):
        title = " ".join(((w.get("title") or {}).get("title") or "").split())
        if not title or "conflicting licenses" in title:      # record hidden by its licence
            continue
        links = w.get("links") or []
        url = next((x.get("url") for x in links if x.get("type") == "doi" and x.get("url")), None) or w.get("zbmath_url")
        if not url:
            continue
        authors = [a.get("name", "") for a in ((w.get("contributors") or {}).get("authors") or [])[:3]]
        series = ((w.get("source") or {}).get("series") or [{}])[0]
        review = " ".join(x.get("text", "") for x in (w.get("editorial_contributions") or [])
                          if x.get("language", "English") == "English")
        keywords = " ".join(w.get("keywords") or [])
        out.append({"title": title, "url": url,
                    "snippet": _meta_snippet(authors, w.get("year"), None, review or keywords, series.get("title")),
                    "text": " ".join([title, review, keywords, " ".join(a for a in authors if a), series.get("title") or ""]),
                    "src": "zbmath"})
        if len(out) >= topn:
            break
    return out


def _decode_bing(href):
    if "bing.com/ck/a" in href:
        u = parse_qs(urlparse(href).query).get("u", [""])[0]
        if u.startswith("a1"):
            s = u[2:]
            s += "=" * (-len(s) % 4)
            try:
                dec = base64.urlsafe_b64decode(s).decode("utf-8", "replace")
                return dec if dec.startswith("http") else "https://" + dec
            except Exception:
                return href
    return href


async def _bing(client, query, topn):
    r = await client.get("https://www.bing.com/search", params={"q": query, "setlang": "en-US", "cc": "US"})
    if r.status_code >= 400:
        raise ToolError("bing %d" % r.status_code)
    soup = BeautifulSoup(r.text, "html.parser")
    out = []
    for li in soup.select("li.b_algo"):
        a = li.select_one("h2 a")
        p = li.select_one(".b_caption p") or li.select_one("p")
        if a is None or not a.get("href", "").startswith("http"):
            continue
        title = a.get_text(" ", strip=True)
        snippet = p.get_text(" ", strip=True) if p else ""
        url = _decode_bing(a["href"])
        if domain_of(url) in ("www.bing.com", "bing.com", "go.microsoft.com"):
            continue
        out.append({"title": title, "url": url, "snippet": snippet, "text": title + " " + snippet, "src": "bing"})
        if len(out) >= topn:
            break
    return out


_bing_state = {"bad": 0, "off_until": 0.0}
_search_lock = asyncio.Lock()
_search_cache = {}
_arxiv_next = [0.0]
_gates = {}


def _gate():
    """At most two searches at a time: a turn may issue several, but the backends dislike bursts."""
    loop = asyncio.get_running_loop()
    if loop not in _gates:
        _gates[loop] = asyncio.Semaphore(2)
    return _gates[loop]


def _search_client():
    """Direct: the scholarly and site APIs are reachable without the proxy, and a proxy hop only
    adds latency and failures. (Pages are fetched with `_get`, which tries the proxy first.)"""
    return httpx.AsyncClient(timeout=25.0, follow_redirects=True, trust_env=False,
                             headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})


def _url_key(u):
    """The same page from two backends must be shown once: compare without scheme, www and version."""
    u = re.sub(r"^https?://(www\.)?", "", (u or "").strip().lower()).rstrip("/")
    u = u.replace("ar5iv.labs.arxiv.org/html/", "arxiv.org/html/")   # ar5iv's conversion and arXiv's own: one page
    return re.sub(r"(arxiv\.org/(?:abs|html|pdf)/[^\s/]+(?:/[^\s/]+)?)v\d+$", r"\1", u)   # new ids and math/0201001 ones


ARXIV_ID = r"((?:[\w\-]+/)?\d{7}|\d{4}\.\d{4,5})"       # 1501.04121 or math/0201001


def _paper_key(u):
    """For dropping duplicates: one key per arXiv paper, whichever of its addresses a backend listed
    (the abstract page, the full text, its DOI)."""
    k = _url_key(u)
    m = re.search(r"arxiv\.org/(?:abs|html|pdf)/" + ARXIV_ID, k) or re.search(r"doi\.org/10\.48550/arxiv\." + ARXIV_ID, k)
    return "arxiv:" + m.group(1) if m else k


def _pick(core, lists, topn, site=None, trusted=(), loose=False):
    """Merge the backends' lists, drop duplicates and keep what matches the query: strictly first;
    the loose pass (used when nothing passes) still requires most of the query's words to occur."""
    merged, seen = [], set()
    for r in [x for lst in lists if isinstance(lst, list) for x in lst]:
        k = _paper_key(r["url"]) or re.sub(r"[^a-z0-9]", "", (r["title"] or "").lower())[:60]
        if not k or k in seen or (site and r["src"] not in trusted and not domain_of(r["url"]).endswith(site)):
            continue
        seen.add(k)
        merged.append(r)
    toks = _sig(core)
    core_n = _norm(core)
    phrases = [p.strip('"').lower() for p in re.findall(r'"[^"]+"', core)]
    scored = []
    for r in merged:
        hits, need = _score(core, r["text"])
        low = _norm(r["text"])
        phrase_ok = all(_norm(p) in low for p in phrases) if phrases else True
        if r["src"] in trusted:              # a dedicated backend already searched that site
            ok = True
        elif not toks:                       # a bare OEIS id or the like: only a literal match will do
            ok = bool(core_n) and core_n in low
        elif loose:
            # a weaker match is still a match, but at least half of the query's words have to occur
            ok = hits >= max(2, -(-need // 2)) and (phrase_ok or hits == need)
        else:
            ok = phrase_ok and hits >= _needed(need)
        if ok:
            scored.append((-hits, len(scored), r))
    scored.sort(key=lambda x: (x[0], x[1]))
    return [r for _, _, r in scored][:topn]


async def web_search(query, topn=10):
    """Run the scholarly / site backends, merge their lists and keep the results that match the query."""
    topn = max(1, min(int(topn or 10), 20))
    key = (query.strip().lower(), topn)
    if key in _search_cache:
        return _search_cache[key]
    m = re.search(r"site:([^\s]+)", query)
    site = m.group(1).lower().strip("/") if m else None
    core = re.sub(r"site:[^\s]+", " ", query).strip()
    gate = _gate()
    async with gate:
        if key in _search_cache:
            return _search_cache[key]
        async with _search_client() as client:
            low = core.lower()
            general = [k for k in ("crossref", "zbmath", "openalex") if k != "openalex" or time.time() >= _openalex_state["off_until"]]
            kinds = list(general)
            if site == "oeis.org":
                kinds = ["oeis"]
            elif "oeis" in low or re.search(r"\bA\d{6}\b", core):
                kinds = ["oeis"] + general
            elif site in ("mathoverflow.net", "mathoverflow", "math.stackexchange.com", "stackexchange.com", "stackoverflow.com") or "mathoverflow" in low:
                kinds = ["stack"]
            elif site == "arxiv.org" or "arxiv" in low:
                kinds = ["arxiv"] + general
            if site and site.endswith("wikipedia.org"):
                kinds = ["wikipedia"]
            builders = {
                "openalex": lambda: _openalex(client, core, topn),
                "crossref": lambda: _crossref(client, _reduced(core) or core, topn),
                "zbmath": lambda: _zbmath(client, _short(core) or core, topn),
                "arxiv": lambda: _arxiv(client, core, topn),
                "oeis": lambda: _oeis(client, core, topn),
                "stack": lambda: _stack(client, core, topn, "mathoverflow" if ("mathoverflow" in low or site == "mathoverflow.net") else "math"),
                "wikipedia": lambda: _wikipedia(client, core, topn),
            }
            res_lists = await asyncio.gather(*[builders[k]() for k in kinds], return_exceptions=True)
            res_lists.insert(0, await _resolve_ids(client, core))
            trusted = {k for k in kinds if k in ("oeis", "stack", "wikipedia")} | {"id"}
            out = _pick(core, res_lists, topn, site, trusted)
            if not out and site:
                # nothing on that site (or no way to search it): the same document elsewhere will do
                out = _pick(core, res_lists, topn, None, trusted)
            if not out:
                # nothing matched strictly: try the remaining general backends under a looser bar
                more = [builders[k]() for k in ("openalex", "crossref") if k not in kinds]
                extra = await asyncio.gather(*more, return_exceptions=True)
                out = _pick(core, list(res_lists) + list(extra), topn, None, trusted, loose=True)
            if out:
                _search_cache[key] = out
                return out
    raise ToolError("Search failed: No results searched!")


def _as_int(v):
    if isinstance(v, bool):
        return None
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def _note_arxiv(ctx, url):
    """Remember which arXiv papers this run has already dealt with: they rank first in the library."""
    m = re.search(r"arxiv\.org/(?:abs|html|pdf)/([\d.]+)", url or "")
    if m:
        ctx.known_arxiv.add(m.group(1))


def _library_hits(ctx, query):
    """The problem's arXiv library, read the way a web engine reads the web: quoted phrases
    verbatim, every other word present. The stand-in for the full-text index of the web, on the
    papers around the problem."""
    lib = getattr(ctx, "library", None)
    if lib is None:
        return []
    out, seen = [], set()
    for r in lib.search(query, limit=8, prefer=getattr(ctx, "known_arxiv", ())):
        k = _url_key(r["url"])
        if k not in seen:
            seen.add(k)
            out.append(r)
    return out


def _cache_hits(ctx, query):
    """Pages fetched earlier in this run that hold every quoted phrase of the query: quoted again,
    such a page is returned, as Google would return the page holding the sentence."""
    cache = getattr(ctx, "fetch_cache", None)
    phrases = [_squash(p) for p in re.findall(r'"([^"]{12,})"', query or "")]
    phrases = [p for p in phrases if len(p) >= 8]
    if not phrases or not cache:
        return []
    out = []
    for url, page in list(cache.items()):
        if all(p in page.squashed() for p in phrases):
            plain = page.plain()
            around = " ".join(plain[max(0, plain.find(phrases[0][:14])):][:320].split()) if phrases[0][:14] in plain \
                else " ".join(plain.split())[:320]
            out.append({"title": page.title or url, "url": url,
                        "snippet": "%s: the quoted phrase occurs in this page (fetched earlier). %s …" % (domain_of(url), around),
                        "text": (page.title or "") + " " + " ".join(plain.split())[:4000], "src": "id"})
    return out[:6]


async def _prefetch_arxiv_fulltext(ctx, page):
    """An arXiv abstract page links to the paper's full text (HTML and PDF): have those too, so
    that later phrase searches and `open` can use them. The library's copy comes first."""
    m = re.search(r"arxiv\.org/abs/([\d.]+)", page.url or "")
    lib = getattr(ctx, "library", None)
    if m and lib is not None:
        stored = lib.url_of(m.group(1))
        if stored and stored not in ctx.fetch_cache:
            try:
                await fetch_page(ctx, stored)
            except Exception:
                pass
    for href in page.links.values():
        if ("//arxiv.org/html/" in href or "//arxiv.org/pdf/" in href) and href not in ctx.fetch_cache:
            try:
                await fetch_page(ctx, href)
            except Exception:
                pass


async def _record_page(url):
    """A DOI whose landing page cannot be read (paywalled, script-only, bot-protected): show the
    bibliographic record instead, so that `open` still tells the agent what the paper is."""
    m = re.search(r"doi\.org/(10\.\d{4,9}/[^\s?#]+)", url or "")
    if not m:
        return None
    doi = m.group(1).rstrip(".,;)")
    try:
        if doi.lower().startswith("10.48550/arxiv."):      # doi.org forwards to arxiv.org itself
            return None
        r = await _get("https://api.crossref.org/works/" + quote(doi), accept="application/json", timeout=30)
        if r.status_code != 200:
            # not a Crossref DOI: repositories (Zenodo and the like) register with DataCite
            r = await _get("https://api.datacite.org/dois/" + quote(doi), accept="application/json", timeout=30)
            if r.status_code != 200:
                return None
            a = r.json().get("data", {}).get("attributes") or {}
            title = " ".join(((a.get("titles") or [{}])[0].get("title") or "").split())
            if not title:
                return None
            desc = " ".join(BeautifulSoup(d.get("description") or "", "html.parser").get_text(" ", strip=True)
                            for d in (a.get("descriptions") or []))
            related = ["%s: %s" % (x.get("relationType", ""), x.get("relatedIdentifier", ""))
                       for x in (a.get("relatedIdentifiers") or [])][:12]
            text = "\n".join(["Title: %s" % title,
                              "Authors: %s" % "; ".join(c.get("name", "") for c in (a.get("creators") or [])),
                              "Publication date: %s" % (a.get("published") or a.get("publicationYear") or ""),
                              "DOI: %s" % doi, "Publisher: %s" % (a.get("publisher") or ""),
                              "Abstract: %s" % desc if desc else "", "Landing page: %s" % (a.get("url") or ""),
                              "", "The landing page could not be read; this is the repository's record.",
                              "Related identifiers:"] + related)
            return Page(url=url, title=title, text=text)
        w = r.json().get("message") or {}
        title = " ".join(BeautifulSoup(" ".join(w.get("title") or []), "html.parser").get_text(" ", strip=True).split())
        if not title:
            return None
        authors = ["%s %s" % (a.get("given", ""), a.get("family", "")) for a in (w.get("author") or [])]
        year = ((w.get("issued") or {}).get("date-parts") or [[None]])[0][0]
        abstract = BeautifulSoup(w.get("abstract") or "", "html.parser").get_text(" ", strip=True)
        src = " ".join(w.get("container-title") or [])
        vol = " ".join(str(w.get(k, "") or "") for k in ("volume", "issue", "page")).strip()
        refs = []
        for x in (w.get("reference") or [])[:60]:
            if x.get("unstructured"):
                refs.append(x["unstructured"])
            else:
                refs.append(" ".join(s for s in [(x.get("author") or ""), (x.get("year") or ""), (x.get("article-title") or x.get("volume-title") or ""),
                                                 (x.get("journal-title") or ""), ("doi:" + x["DOI"]) if x.get("DOI") else ""] if s))
        pdf = next((x.get("URL") for x in (w.get("link") or []) if "pdf" in (x.get("content-type") or "")), None)
        text = "\n".join(["Title: %s" % title, "Authors: %s" % "; ".join(a.strip() for a in authors),
                          "Published: %s" % year, "In: %s%s" % (src, (" %s" % vol).rstrip()), "DOI: %s" % doi,
                          "Abstract: %s" % abstract if abstract else "", "",
                          "Publisher page could not be read; this is the bibliographic record.",
                          "Full text: %s" % pdf if pdf else "", "",
                          "References (%d shown):" % len(refs)] + ["%d. %s" % (i + 1, t) for i, t in enumerate(refs)])
        return Page(url=url, title=title, text=text, links={"0": pdf} if pdf else {})
    except Exception:
        return None


# ---------------------------------------------------------------- tools
class ServerState:
    """What the four tools need, with no framework types.

    `library` is a mcp_search.library.Library or None; `visit_llm` is supplied by server.py.
    """

    def __init__(self, library=None):
        self.library = library
        self.fetch_cache = {}
        self.known_arxiv = set()
        self.browser = BrowserState()

    def finish(self, text):
        return text

    def fail(self, text):
        return text

    async def visit_llm(self, prompt):
        raise NotImplementedError


async def _resolve_link(state, page, n):
    """A cached replay page carries the reference's result titles but only the links the
    reference happened to open.  Resolve a missing result id by searching its title in the local
    library or the live backends; the URL of the best title/domain match is the link."""
    text = "\n".join(page.lines)
    m = re.search(r"【%d†([^†]+)†([^】]+)】" % n, text)
    if not m:
        return None
    title, dom = m.group(1).strip(), m.group(2).strip().lower()
    key = _squash(title)

    def pick(rows):
        best = None
        for r in rows:
            if not r.get("url"):
                continue
            t = _squash(r.get("title") or "")
            same_dom = domain_of(r["url"]).lower().endswith(dom) or dom.endswith(domain_of(r["url"]).lower())
            hit = key and (key in t or t in key)
            if hit and (same_dom or not best):
                return r["url"]
            if same_dom and best is None:
                best = r["url"]
        return best

    try:
        if getattr(state, "library", None) is not None:
            url = pick(state.library.search(title, limit=8) or [])
            if url:
                return url
    except Exception:
        pass
    try:
        url = pick(await web_search(title, 5) or [])
        if url:
            return url
    except Exception:
        pass
    return None


def make_tools(state):
    """The four browser tools, named as Claude Code's MCP server expects them."""

    async def search(query: str, topn: int = 10) -> str:
        """Conduct a web search with a search engine and return the top results.

        Args:
          query: The search query. Use exact phrases in quotes, author and title, or `site:` filters when you need precision.
          topn: How many results to return (at most 20).
        """
        lib_hits = _library_hits(state, query)
        local = _cache_hits(state, query)
        # Replay mode: the reference's own result page for this exact query, when one was recorded.
        cached = getattr(state, "cached_search", None)
        if cached is not None:
            try:
                hit = cached(query)
            except Exception:
                hit = None
            if hit is not None:
                return state.finish(hit)
        timeout = float(os.environ.get("HY4_SEARCH_TIMEOUT", "30"))
        try:
            res = await asyncio.wait_for(web_search(query, topn), timeout=timeout)
        except asyncio.TimeoutError:
            res = []
            if not local and not lib_hits:
                return state.fail("Search timed out after %.0fs: %s" % (timeout, query))
        except ToolError as e:
            res = []
            if not local and not lib_hits:
                return state.fail(str(e))
        except Exception as e:
            res = []
            if not local and not lib_hits:
                return state.fail("Search failed: %s" % type(e).__name__)
        try:
            from .library import parse_query
            has_phrase = bool(parse_query(query)[1])
        except Exception:
            has_phrase = bool(re.search(r'"[^"]{12,}"', query or ""))
        # A quoted sentence is a lookup inside a text, and the full-text library answers it best.
        # Plain words look for documents on the subject: the catalogues (title and abstract) come
        # first, the full texts follow.
        seen, merged = set(), []
        for r in ((lib_hits + local + res) if has_phrase else (res + lib_hits + local)):
            k = _url_key(r.get("url", ""))
            if r.get("url") and k not in seen:
                seen.add(k)
                merged.append(r)
        res = merged
        links = {}
        parts = []
        st = state.browser
        for i, r in enumerate(res):
            links[str(i)] = r["url"]
            _note_arxiv(state, r["url"])
            st.meta.setdefault(_url_key(r["url"]), {"title": r["title"], "snippet": r["snippet"]})
            parts.append("  * \u3010%d\u2020%s\u2020%s\u3011\n\n%s" % (i, r["title"], domain_of(r["url"]), r["snippet"]))
        text = "\nURL: \n# Search Results for: %s\n\n%s" % (query, "\n\n".join(parts))
        page = Page(url="", title="Search Results for: %s" % query, text=text, links=links, kind="search")
        st.add(page)
        return state.finish(render(page, page.pid, 0, None))

    def _cached_page(hit):
        """A replay page with every line the reference ever saw, in absolute positions."""
        total = hit.get("total")
        windows = hit.get("windows") or []
        if windows:
            n = (int(total) + 1) if isinstance(total, (int, float)) else \
                max((int(w.get("loc") or 0) + len(w.get("lines") or []) for w in windows), default=0)
            lines = [""] * max(0, n)
            for w in windows:
                at = int(w.get("loc") or 0)
                for i, line in enumerate(w.get("lines") or []):
                    j = at + i
                    if 0 <= j < len(lines) and not lines[j]:
                        lines[j] = line
            page = Page(hit.get("url") or "", hit.get("title") or "", "\n".join(lines))
            page.lines = lines
            page.total_override = (int(total) if isinstance(total, (int, float)) else len(lines) - 1)
        else:
            old = hit.get("lines") or []
            page = Page(hit.get("url") or "", hit.get("title") or "", "\n".join(old))
            page.lines = list(old)
            page.total_override = (int(total) if isinstance(total, (int, float)) else len(old) - 1)
        page.cache_entry = hit
        page._tok = None
        return page

    def _match_window(entry, loc, num_lines):
        """The reference's own window for this (loc, num_lines) call, if it made one."""
        req = int(num_lines) if isinstance(num_lines, (int, float)) and num_lines > 0 else None
        cands = [w for w in (entry.get("windows") or []) if int(w.get("loc") or 0) == int(loc)]
        if not cands:
            return None
        for w in cands:
            if w.get("req_num_lines") == req:
                return w
        if req is None:
            for w in cands:
                if w.get("req_num_lines") is None:
                    return w
        return cands[0]

    def _covered(entry, loc):
        """Whether any recorded window covers this line (otherwise the replay page has a gap)."""
        for w in entry.get("windows") or []:
            at = int(w.get("loc") or 0)
            if at <= loc < at + len(w.get("lines") or []):
                return True
        return False

    async def _open_url(url):
        """Fetch the page; when it cannot be read (paywalled, bot-protected), show what the search
        engine has on it rather than nothing.  A page the reference actually opened is returned
        from the replay cache, exactly as the reference saw it."""
        cached = getattr(state, "cached_page", None)
        if cached is not None:
            hit = cached(url)
            if hit:
                return _cached_page(hit)
        try:
            _note_arxiv(state, url)
            return await fetch_page(state, url)
        except ToolError as e:
            meta = state.browser.meta.get(_url_key(url))
            if not meta:
                raise
            return Page(url=url, title=meta["title"],
                        text="%s\n\n%s\n\n[The page itself could not be read (%s); this is the search engine's "
                             "record of it.]" % (meta["title"], meta["snippet"], str(e)[:160]))

    async def open(id: str | int = -1, cursor: int = -1, loc: int = -1, num_lines: int = -1) -> str:
        """Open a search result by its number, or a URL, and show a window of the page.

        Args:
          id: The number of a result on the page given by `cursor`, or a URL string. Leave it out (or use -1) to move within the page that is already open.
          cursor: The page to use (the number in brackets at the top of a display). Defaults to the current page.
          loc: Line number to start from (0-based). Defaults to the top of the page.
          num_lines: How many lines to show. Defaults to about a screenful.
        """
        try:
            st = state.browser
            n = _as_int(id)
            if isinstance(id, str) and id.startswith(("http://", "https://", "view-source:")):
                # A URL can be opened without a search page first.
                target = await _open_url(id)
            else:
                page = st.get(cursor)
                if n is not None and n >= 0:
                    if str(n) not in page.links:
                        url = await _resolve_link(state, page, n)
                        if not url:
                            raise ToolError("Invalid link id `%s`." % n)
                        target = await _open_url(url)
                    else:
                        target = await _open_url(page.links[str(n)])
                elif n is not None:
                    target = page                      # scroll within the open page: nothing to fetch
                else:
                    raise ToolError("Invalid id `%s`. Give a result number or a URL." % id)
            st.add(target)
            start = int(loc) if isinstance(loc, (int, float)) and loc > 0 else 0
            entry = getattr(target, "cache_entry", None)
            if entry is not None:
                win = _match_window(entry, start, num_lines)
                if win is not None:
                    return state.finish(render_window(target, target.pid, win))
                if not _covered(entry, start) and target.url:
                    # The replay page has a hole here (the reference never scrolled this far).
                    # Take the full text instead of showing blank lines.
                    try:
                        live = await fetch_page(state, target.url)
                        if live.lines and start <= (live.total_override if live.total_override is not None
                                                    else len(live.lines) - 1):
                            st.add(live)
                            return state.finish(render(live, live.pid, start, num_lines))
                    except Exception:
                        pass
            return state.finish(render(target, target.pid, start, num_lines))
        except ToolError as e:
            return state.fail(str(e))
        except Exception as e:
            return state.fail("Failed to fetch URL %s: %s" % (id, type(e).__name__))

    async def find(pattern: str, cursor: int = -1) -> str:
        """Find text in a page you have opened and show the matches with their line numbers.

        Args:
          pattern: Text to look for (case-insensitive).
          cursor: The page to search in. Defaults to the current page.
        """
        try:
            st = state.browser
            page = st.get(cursor)
            entry = getattr(page, "cache_entry", None)
            if entry is not None:
                hit = (entry.get("find") or {}).get(" ".join((pattern or "").lower().split()))
                if hit is not None:
                    lines = list(hit.get("lines") or [])
                    res = Page(url="%s/find?pattern=%s" % (page.url, pattern),
                               title="Find results for text: `%s` in `%s`" % (pattern, page.title),
                               text="\n".join(lines), kind="find")
                    res.lines = lines
                    res.total_override = int(hit.get("total", len(lines) - 1))
                    res._tok = None
                    st.add(res)
                    return state.finish(render(res, res.pid, 0, None))
            if page.kind in ("search", "find"):
                raise ToolError("Cannot run `find` on search results page or find results page")
            lines = [strip_links(l) for l in page.lines]
            chunks = []
            i = 0
            pat = pattern.lower()
            while i < len(lines) and len(chunks) < 50:
                if pat in lines[i].lower():
                    chunks.append("# \u3010%d\u2020match at L%d\u3011\n%s" % (len(chunks), i, "\n".join(lines[i:i + 4])))
                    i += 4
                else:
                    i += 1
            if not chunks:
                # The library's arXiv HTML wraps paragraphs differently from the reference's
                # reader, so a phrase such as "log-balanced if" can straddle a line break.
                # Match over a short window of lines and report the first line of the window.
                norm = [" ".join(strip_links(l).lower().split()) for l in lines]
                pat_s = " ".join(pat.split())
                i = 0
                while i < len(norm) and len(chunks) < 50:
                    joined, hit = "", None
                    for j in range(i, min(i + 4, len(norm))):
                        joined = (joined + " " + norm[j]).strip()
                        if pat_s and pat_s in joined:
                            hit = j
                            break
                    if hit is not None:
                        chunks.append("# \u3010%d\u2020match at L%d\u3011\n%s" % (
                            len(chunks), i, "\n".join(lines[i:i + 4])))
                        i = hit + 1
                    else:
                        i += 1
            text = "\n\n".join(chunks) if chunks else "No `find` results for pattern: `%s`" % pattern
            res_page = Page(url="%s/find?pattern=%s" % (page.url, pattern),
                            title="Find results for text: `%s` in `%s`" % (pattern, page.title), text=text,
                            links={str(k): page.url for k in range(len(chunks))}, kind="find")
            st.add(res_page)
            return state.finish(render(res_page, res_page.pid, 0, None))
        except ToolError as e:
            return state.fail(str(e))
        except Exception as e:
            return state.fail("Error: %s" % type(e).__name__)

    async def visit(url: str, goal: str) -> str:
        """Visit a URL and extract the information relevant to your goal.

        Args:
          url: The URL to visit.
          goal: What you want to learn from the page.
        """
        cached = getattr(state, "cached_visit", None)
        if cached is not None:
            hit = cached(url, goal)
            if hit and hit.get("answer"):
                return state.finish(hit["answer"])
        page = None
        cp = getattr(state, "cached_page", None)
        if cp is not None:
            hit = cp(url)
            if hit:
                page = Page(url=hit.get("url") or url, title=hit.get("title") or url,
                            text="\n".join(hit.get("lines") or []))
        if page is None:
            try:
                page = await fetch_page(state, url)
            except ToolError as e:
                return state.fail("Failed to fetch URL: %s" % e)
            except Exception as e:
                return state.fail("Failed to fetch URL: Failed to fetch URL %s: %s" % (url, type(e).__name__))
        content = "\n".join(strip_links(l) for l in page.lines[:450])[:14000]
        prompt = "The useful information in %s for user goal %s as follows: \n\n%s" % (url, goal, content)
        try:
            answer = await state.visit_llm(prompt)
        except Exception:
            return state.fail("[visit] Failed to parse using llm. URL: %s" % url)
        return state.finish(answer)

    return {"search": search, "open": open, "find": find, "visit": visit}

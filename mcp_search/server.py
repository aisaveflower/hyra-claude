"""search_tools MCP server for the Claude Code harness behind the Hy4 runs.

Claude Code is configured with this server under the key `search_tools`, so the four tools appear
as `mcp__search_tools__search`, `...__open`, `...__find` and `...__visit` — the names the Hy4
trajectories use.

Configuration (all through the environment, set by run.py / .mcp.json):

  HY4_PROBLEM         problem id, e.g. HYM001; selects library/<id>/library.sqlite
  HY4_LIBRARY_ROOT    root of the per-problem arXiv libraries (default: <project>/library)
  HY4_LIBRARY         explicit path to one library.sqlite (overrides HY4_PROBLEM)
  ANTHROPIC_AUTH_TOKEN / ANTHROPIC_API_KEY   token for the visit LLM
  ANTHROPIC_BASE_URL  Anthropic-compatible endpoint (default: https://api.anthropic.com)
  HY4_VISIT_MODEL     model used by visit (default: glm-5.3-flash; a trailing [1m] is stripped)
  HY4_VISIT_OPENAI_BASE  optional OpenAI-compatible fallback (default: Zhipu paas/v4)

Nothing in this process may print to stdout: stdout is the MCP JSON-RPC channel.
"""
import asyncio
import json
import logging
import os
import re
import sys

from mcp.server.mcpserver import MCPServer

from . import browser
from .library import Library

log = logging.getLogger("search_tools")


def _cache_key(q):
    q = (q or "").lower()
    q = re.sub(r"[\"\u201c\u201d\u2018\u2019]", "", q)
    return " ".join(q.split())


def _token():
    return os.environ.get("ANTHROPIC_AUTH_TOKEN") or os.environ.get("ANTHROPIC_API_KEY") or ""


def _base():
    return (os.environ.get("ANTHROPIC_BASE_URL") or "https://api.anthropic.com").rstrip("/")


def _visit_model():
    return (os.environ.get("HY4_VISIT_MODEL") or "glm-5.3-flash").replace("[1m]", "")


class State(browser.ServerState):
    """ServerState plus the one LLM call the `visit` tool needs, and the optional replay cache."""

    def __init__(self, library=None, search_cache=None, page_cache=None, visit_cache=None):
        super().__init__(library)
        self.search_cache = search_cache or {}
        self.page_cache = page_cache or {}
        self.visit_cache = visit_cache or {}
        # Quotes and spacing are the model's, not the reference's: a second key lets a reworded
        # query still hit the recorded page.
        self._norm_cache = {}
        for k, v in self.search_cache.items():
            self._norm_cache.setdefault(_cache_key(k), v)

    def cached_page(self, url):
        return self.page_cache.get((url or "").strip().rstrip("/").lower())

    def cached_visit(self, url, goal):
        k = (url or "").strip().rstrip("/").lower() + "\n" + " ".join((goal or "").lower().split())
        return self.visit_cache.get(k)

    def cached_search(self, query):
        """The reference's own result page for this query, if we recorded one."""
        key = (query or "").strip().lower()
        entry = self.search_cache.get(key) or self._norm_cache.get(_cache_key(query))
        if not entry:
            return None
        lines = entry.get("lines") or []
        if not lines:
            return None
        links = {str(k): v for k, v in (entry.get("links") or {}).items()}
        page = browser.Page(url="", title="Search Results for: %s" % query,
                            text="\n".join(lines), links=links, kind="search")
        self.browser.add(page)
        # What the search engine showed for each result, for `open`'s fallback when a fetch fails.
        import re
        for i, line in enumerate(lines):
            for m in re.finditer(r"【(\d+)†(.+?)†([^】]+)】", line):
                url = links.get(m.group(1))
                if not url:
                    continue
                snippet = " ".join(lines[i + 1:i + 4]).strip()
                self.browser.meta.setdefault(browser._url_key(url),
                                             {"title": m.group(2), "snippet": snippet})
        return browser.render(page, page.pid, 0, None)

    async def visit_llm(self, prompt):
        import httpx

        token = _token()
        if not token:
            raise RuntimeError("no ANTHROPIC_AUTH_TOKEN/ANTHROPIC_API_KEY for the visit LLM")
        model = _visit_model()
        headers = {"x-api-key": token, "anthropic-version": "2023-06-01",
                   "content-type": "application/json"}
        body = {"model": model, "max_tokens": 3000, "temperature": 0.3,
                "thinking": {"type": "disabled"},
                "messages": [{"role": "user", "content": prompt}]}
        async with httpx.AsyncClient(timeout=httpx.Timeout(90.0, connect=15.0), trust_env=False) as c:
            try:
                r = await c.post(_base() + "/v1/messages", headers=headers, json=body)
                if r.status_code == 200:
                    parts = [b.get("text", "") for b in (r.json().get("content") or [])
                             if isinstance(b, dict) and b.get("type") == "text"]
                    text = "".join(parts).strip()
                    if text:
                        return text
                log.warning("visit anthropic endpoint returned %s", r.status_code)
            except Exception as e:
                log.warning("visit anthropic call failed: %s", type(e).__name__)
            # Some gateways expose only the OpenAI-compatible route.
            obase = (os.environ.get("HY4_VISIT_OPENAI_BASE")
                     or "https://open.bigmodel.cn/api/paas/v4").rstrip("/")
            try:
                r = await c.post(obase + "/chat/completions",
                                 headers={"Authorization": "Bearer " + token,
                                          "content-type": "application/json"},
                                 json={"model": model, "temperature": 0.3, "max_tokens": 3000,
                                       "messages": [{"role": "user", "content": prompt}]},
                                 timeout=30.0)
                if r.status_code == 200:
                    text = (r.json()["choices"][0]["message"].get("content") or "").strip()
                    if text:
                        return text
                log.warning("visit openai endpoint returned %s", r.status_code)
            except Exception as e:
                log.warning("visit openai call failed: %s", type(e).__name__)
        raise RuntimeError("visit LLM unavailable")


def build_state():
    pid = os.environ.get("HY4_PROBLEM") or ""
    if not pid:
        # MCP servers normally inherit the session's cwd; runs/<PID>/workspace identifies the problem.
        import re
        m = re.search(r"runs[\\/](HYM\d{3})[\\/]workspace", os.getcwd())
        if m:
            pid = m.group(1)
    lib = None
    explicit = os.environ.get("HY4_LIBRARY")
    if explicit:
        try:
            lib = Library(explicit, create=False)
        except FileNotFoundError:
            lib = None
    elif pid:
        lib = Library.open(pid)
    if lib is None:
        log.info("no local library for this run; live backends only")
    cache = {}
    cache_path = os.environ.get("HY4_SEARCH_CACHE")
    if cache_path:
        try:
            doc = json.load(open(cache_path, encoding="utf-8"))
            cache = doc.get("queries", doc) if isinstance(doc, dict) else {}
            log.info("search replay cache: %d queries from %s", len(cache), cache_path)
        except Exception as e:
            log.warning("could not read HY4_SEARCH_CACHE %s: %s", cache_path, type(e).__name__)
    pages, visits = {}, {}
    page_path = os.environ.get("HY4_PAGE_CACHE")
    if page_path:
        try:
            doc = json.load(open(page_path, encoding="utf-8"))
            pages = doc.get("pages", {}) if isinstance(doc, dict) else {}
            visits = doc.get("visits", {}) if isinstance(doc, dict) else {}
            log.info("page replay cache: %d pages, %d visits from %s", len(pages), len(visits), page_path)
        except Exception as e:
            log.warning("could not read HY4_PAGE_CACHE %s: %s", page_path, type(e).__name__)
    state = State(lib, cache, pages, visits)

    # A global corpus needs to know which papers belong to this problem: they are ranked first by
    # Library.search(prefer=...).  HY4_PREFER is either a JSON file (pid -> [arxiv ids], or a plain
    # list) or a comma-separated list.
    prefer = os.environ.get("HY4_PREFER")
    if prefer:
        ids = []
        try:
            if os.path.isfile(prefer):
                data = json.load(open(prefer, encoding="utf-8"))
                ids = data.get(pid, []) if isinstance(data, dict) else data
            else:
                ids = prefer.split(",")
        except Exception as e:
            log.warning("could not read HY4_PREFER %s: %s", prefer, type(e).__name__)
        state.known_arxiv.update(str(x).strip().lower() for x in ids if str(x).strip())
        log.info("prefer %d papers for %s", len(state.known_arxiv), pid or "(global)")
    return state


def main():
    logging.basicConfig(stream=sys.stderr, level=logging.INFO,
                        format="%(asctime)s search_tools %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    state = build_state()
    tools = browser.make_tools(state)
    server = MCPServer("search_tools")
    for name in ("search", "open", "find", "visit"):
        server.add_tool(tools[name], name=name, structured_output=False)
    server.run()


if __name__ == "__main__":
    main()

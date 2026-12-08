# Search engine: reference vs local

The reference Hy4 runs used a live web-search engine behind `mcp__search_tools__*`: 80-column result
pages, `L<n>:` line numbers, `【id†title†domain】` links, and `open` / `find` / `visit` to read
sources. That index/backend is not reproducible here. The local system keeps the same MCP
interface and format, and replaces the retrieval layer with three tiers.

## Tier 1 — replay cache (exact, for the reference's own queries)

`build_search_cache.py` records every `search` result page from the reference trajectories:

```
library/search_cache/<PID>.json
  {"queries": {query: {"lines": [...], "links": {"0": url, ...}}}}
```

`build_page_cache.py` records every `open` window and every `find` result page:

```
library/page_cache/<PID>.json
  {"pages": {url: {
      "url": ..., "title": ..., "total": <last line index the reference saw>,
      "windows": [{"loc": a, "num_lines": n, "lines": [...], "total": N,
                   "req_num_lines": <the call's num_lines or null>}],
      "find": {pattern: {"pattern": ..., "lines": [...], "total": M}}}},
   "visits": {url + "\n" + goal: {...}}}
```

`search` checks the query cache first. A query the reference actually asked returns its own
result page: titles, snippets, domains and line numbers are identical (verified line-for-line on
HYM001); only the page id `[n]` (ours is global) differs. For a cached result whose URL the
reference never opened, `open` resolves the title/domain through the local corpus or a live
search.

`open` checks the window cache first and returns the reference's own window — same `loc`, same
lines, same `**viewing lines [a - b] of N**` header. `find` checks the recorded find pages first
and returns the reference's own matches, including the absolute `L<n>` numbers and the 0-match
message. This is what makes HYM002's `find("log-balanced if")` return `match at L218` even though
the replay page also contains only the windows the reference happened to load. For a location no
recorded window covers, `open` takes the live/full-text page instead of showing a hole.

## Tier 2 — local arXiv FTS5 corpus

`build_library.py` extracts the arXiv papers that appear in the reference trajectories:

| manifest | unique arXiv ids |
|---|---:|
| pass_01 (52 problems) | 2,162 |
| all 8 passes | 13,274 |

The build is text-only and resumable:

- 2023+ papers: `arxiv.org/html/<id>` → 80-column text page
- older papers: title + authors + abstract from the arXiv API
- `--backfill` replaces those abstracts with the full text (arXiv HTML, ar5iv HTML, then the PDF)
- no LaTeX is ever stored; the raw HTML/PDF is not kept

`python build_library.py --backfill --problem HYM002 --db library/GLOBAL_P1/library.sqlite`
upgrades one problem's papers in a couple of minutes; `--backfill` without `--problem` walks the
whole corpus (hours). Stored as SQLite (`papers`, `papers_fts`) + `pages/<id>.json`.

`Library.search` ranks the current problem's reference ids first (`HY4_PREFER`); `search`
merges library hits with live results (quoted phrases put the library first).

## Tier 3 — live scholarly APIs

OpenAlex, Crossref, arXiv, OEIS, StackExchange, zbMATH and Wikipedia, with a proxy (default
`127.0.0.1:7897`) and a 30 s cap (`HY4_SEARCH_TIMEOUT`). This is the fallback for new queries.

## Measured behaviour

Retrieval fidelity against the reference's own result pages (HYM001 pass_01, first 30 queries):

| mode | mean title recall | top-1 | empty when ref non-empty | median latency |
|---|---:|---:|---:|---:|
| live (library + APIs) | 0.322 | 0.30 | 2/20 | 7.18 s |
| replay cache | **1.000** | **1.00** | **0/20** | 0.01 s |

`open`/`find` replay, checked against HYM002 pass_01:

| call | reference | reproduction |
|---|---|---|
| `open(cursor=83, id=0)` on `ar5iv.org/abs/math/0603403` | `[0 - 196] of 6982` | `[0 - 196] of 6982`, 197 identical lines |
| `find("log-balanced if", cursor=84)` | `match at L218` | `match at L218`, identical find page |
| `open(cursor=84, loc=190, num_lines=270)` | `[190 - 459] of 6982` | `[190 - 459] of 6982` |

The page id `[n]` differs because ours is a global counter; the text, absolute line numbers and
`of N` header are the reference's. A location the reference never scrolled to is served from the
full-text library instead of a hole, with that page's own (different) line numbering.

Tool usage, which is a separate behaviour:

| problem | reference search/open/find/visit | reproduction (optional policy) |
|---|---|---:|
| HYM001 | 134 / 100 / 46 / 29 | 73 / 0 / 1 / 55 |
| HYM002 | 204 / 140 / 70 / 18 | 63 / 24 / 0 / 60 (main, before timeout) |

The HYM002 row is from the run made **before** the window/find replay fix (the model worked
around the truncated pages with `Bash` + PDF downloads, which is why that run was stopped). The
new run uses the v2 page cache and the full-text library. `SOURCE_POLICY` (on by default for
`glm-5.4`) asks the model to `open` and `find` the primary source; that part is unchanged.

## Reproducing the engines

```bash
python build_library.py --extract pass01
python build_library.py --manifest pass01 --db library/GLOBAL/library.sqlite --lanes 8
python build_library.py --backfill --problem HYM002 --db library/GLOBAL_P1/library.sqlite
python build_search_cache.py --all --pass all
python build_page_cache.py --all --pass all
python test_search_soak.py --problem HYM001 --searches 30 --open-every 3 --mcp-calls 20
```

The caches are derived from the public trajectories; the arXiv corpus is derived from arXiv.
Neither is committed — see `NOTICE.md`.

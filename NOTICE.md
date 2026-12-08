# NOTICE

This repository is a reproduction harness. Its own code is MIT-licensed (see `LICENSE`). The
following inputs are not authored here and remain under their own terms:

## Hy4 reference dataset

- `hymath52-hy4-trajectories` — the public Hy4 release: 52 open problems, 416 agent trajectories,
  reference answers and reviews. The 52 files in `problems/` and the arXiv-id manifests derived
  from the trajectories (`data/reference_*.json`) come from that release.
- The reference trajectories, their chain-of-thought and tool transcripts are not committed here;
  `scripts/fetch_dataset.py` fetches/extracts the public release, and `HY4_DATASET` points at its
  `problems/` directory.

## Upstream code

- `mcp_search/browser.py`, `mcp_search/library.py` are ports of the author's earlier local-browser prototype.
- The page format (`L<n>:` lines, `【id†title†domain】`, 80-column views) mirrors the gpt-oss
  "simple browser" tool format; the code here is a reimplementation.
- `tools/build_tool_chain.py` is the trajectory parser from the same project.
- `compare.py` / `judge.py` are adapted from the same project.

## Harness and model providers

- The agent harness is the locally installed Claude Code (Anthropic). Its own license and terms
  apply; this repository does not redistribute Claude Code.
- GLM 5.4 / GLM Flash are served by Zhipu's Anthropic-compatible endpoint; their terms apply.
  No API key or token is committed here: `run.py` reads the user's existing
  `~/.claude/settings.json` (or `HY4_AUTH_SETTINGS`) and passes the token to child processes only.

## Web material

- Search-result pages, opened pages and visit answers recorded in `library/search_cache/` and
  `library/page_cache/` are snapshots of third-party pages (arXiv, OEIS, journals, MathOverflow,
  etc.) used to replay the reference environment. These directories are **not** committed; they
  are rebuilt from the public trajectories with `build_search_cache.py` / `build_page_cache.py`.
- The local arXiv corpus in `library/` is extracted text (HTML/abstract) of arXiv papers, built
  from the public arXiv API; it is not committed. Follow arXiv's terms when rebuilding it.

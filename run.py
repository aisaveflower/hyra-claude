# -*- coding: utf-8 -*-
"""Run one problem through the Claude Code harness used for the Hy4 runs.

    python run.py --problem HYM001 --out runs/HYM001
    python run.py --problem HYM001 --no-library --max-minutes 60

The original Hy4 harness is Claude Code; this script gives it the original task prompt, a clean
per-run Claude config (no global CLAUDE.md), the migrated search_tools MCP server, and GLM 5.4 /
GLM Flash model routing.  It captures the full session JSONL, then converts it to the
trajectory.json shape compare.py reads.

Auth (ANTHROPIC_AUTH_TOKEN / ANTHROPIC_BASE_URL) is read from the user's existing
~/.claude/settings.json and passed to the child as environment variables only; nothing is copied
into the run directory and nothing is printed.
"""
import argparse
import atexit
import glob
import json
import os
import shutil
import subprocess
import sys
import time
import uuid

sys.stdout.reconfigure(encoding="utf-8")

ROOT = os.path.dirname(os.path.abspath(__file__))


def _resolve_claude():
    """The npm `claude` on Windows is a .cmd shim; CreateProcess cannot run it directly, so
    resolve it to the native claude.exe next to node_modules when possible."""
    p = shutil.which("claude")
    if p and p.lower().endswith((".cmd", ".bat")):
        native = os.path.join(os.path.dirname(p), "node_modules", "@anthropic-ai",
                              "claude-code", "bin", "claude.exe")
        if os.path.isfile(native):
            return native
    return p


def _default_claude():
    """Standard npm location, without baking in a user name: %APPDATA%\\npm\\..."""
    appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
    for base in (appdata, os.path.join(os.path.expanduser("~"), "AppData", "Roaming")):
        p = os.path.join(base, "npm", "node_modules", "@anthropic-ai", "claude-code",
                         "bin", "claude.exe")
        if os.path.isfile(p):
            return p
    return ""


CLAUDE_EXE = os.environ.get("CLAUDE_EXE") or _resolve_claude() or _default_claude()
AUTH_SETTINGS = (os.environ.get("HY4_AUTH_SETTINGS")
                 or os.path.join(os.path.expanduser("~"), ".claude", "settings.json"))
DATASET = (os.environ.get("HY4_DATASET")
           or os.path.join(os.path.dirname(ROOT), "hymath52-hy4-trajectories", "problems"))
DEFAULT_LIBRARY = os.environ.get("HY4_LIBRARY_ROOT") or os.path.join(ROOT, "library")
DEFAULT_MODEL = "glm-5.4[1m]"
DEFAULT_FLASH = "glm-5.3-flash[1m]"
DEFAULT_PREFER = (os.path.join(ROOT, "data", "reference_pass01.json")
                  if os.path.isfile(os.path.join(ROOT, "data", "reference_pass01.json"))
                  else os.path.join(ROOT, "library", "reference_pass01.json"))

ALLOWED = ["TaskCreate", "TaskGet", "TaskUpdate", "TaskList", "TaskStop", "TaskOutput",
           "SendMessage", "Skill", "Agent", "Task", "Bash", "Read", "Write", "Edit", "Workflow",
           "mcp__search_tools__search", "mcp__search_tools__open",
           "mcp__search_tools__find", "mcp__search_tools__visit"]
DISALLOWED = ["WebSearch", "WebFetch", "Glob", "Grep", "NotebookEdit", "TodoWrite",
              "CronCreate", "CronDelete", "CronList", "ScheduleWakeup", "ReportFindings",
              "EnterWorktree", "ExitWorktree"]

# The reference's main agent opened every run with a burst of TaskCreate; the local build exposes
# the task tools only as deferred tools, so its stock system prompt does not mention them.  This is
# the harness-level task discipline (not a scripted six-step route): without it the model never
# touches the task list, and the reproduced system is missing a structure the reference used.
TASK_HARNESS = """# Task list
- Right after receiving the instructions, break the job into 4-6 focused tasks with TaskCreate (for example: literature search, derivation, verification, write-up).
- Before changing a task, read it with TaskGet; mark it in_progress with TaskUpdate when you start it and completed when it is done. Never leave a task in_progress.
- The reminder that lists the current tasks may be stale: read the task list rather than trusting it."""

# The reference's main agent delegated when it paid off (two literature agents and an auditor on
# HYM001), but not on every problem (HYM031 and four others ran with no subagent at all).  This
# local variant makes delegation mandatory: at least one literature sweep and one adversarial
# audit, at the model's chosen moment, so the GLM 5.4 subagent tracks are always exercised.
DELEGATION_POLICY = """# Delegation (mandatory)
- The Agent tool launches a subagent that does not see your context and returns only its final report; several Agent calls issued in one turn run in parallel.
- You MUST use subagents at least twice during this run:
  1. a broad literature search delegated to one or two general-purpose subagents (different query families and source types), and
  2. an adversarial auditor subagent that checks the proof for gaps, hidden hypotheses and counterexamples before you submit.
- Time the delegations as the original workflow does: delegate when there is a concrete, self-contained brief and the work naturally splits. Do not delegate before such a brief exists, but do not finish the run without the required subagent work.
- Write a self-contained brief for each subagent: the exact question, what you already know, the sources or claims to verify, and the output you need. The subagent does not see this conversation.
- Do not skip delegation because the problem looks short or because you can do the work yourself; the harness requires subagent tracks. Add more subagents if the problem splits further.
- Use the default subagent model (leave model unset) or model: sonnet; both route to the configured subagent model."""

# Sent as the new user turn when --resume continues an interrupted session.  The original problem
# prompt is already in the session history, so this only re-establishes the interrupted state.
RESUME_PROMPT = """Continue the problem from where the previous run was interrupted.

The previous turn ended because the model API returned HTTP 402 (insufficient balance) while two
background literature subagents were still running; their results were lost. The session, the task
list and the workspace (including refs/) are preserved.

Do this first:
1. Review what you already established and what is still missing (TaskList and the workspace files).
2. Re-delegate or redo the interrupted literature work with Agent subagents; keep the required
   subagent tracks (the harness requires them).
3. Continue the mathematical work and finish with a complete proof.md.

Do not restart from scratch, and do not re-open or re-verify sources you already checked."""

# The reference reads primary sources: 100 open / 46 find / 29 visit on HYM001, 140/70/18 on
# HYM002.  GLM 5.4 tends to call visit (one LLM extraction) and skip open/find; this reminder makes
# the source-reading discipline explicit without forcing a route.
SOURCE_POLICY = """# Sources
- Search results are leads, not evidence. Before relying on a paper or a page, open it with open and locate the exact passage with find; use visit when you already know what to extract.
- After every search you actually use, open at least the top two or three promising results and run find for the exact theorem or passage before citing it. Do not rely on a snippet.
- Every external result named in the final proof must have been opened and its hypotheses checked on the page.
- After opening a paper's full text, do not read it window by window. Run find for the exact definition/theorem wording and for the section labels you need ("Theorem", "Proposition", "Corollary"), then open around each match; every cited theorem must be located this way.
- The problem demands an extensive literature search: run many query variants (exact phrases, author + title, site: filters), open the promising results, and check every external theorem and its hypotheses before writing the proof."""

LEAN_PROJECT = os.environ.get("HY4_LEAN_PROJECT", "").strip()
LEAN_POLICY = """# Lean 4 check
Lean 4 + Mathlib is installed in `%s`. Before submitting, put the finite/computational claims of your solution (tables, exact identities, small-case inequalities, explicit counterexamples) in `verify.lean` in the workspace, without `sorry` or `admit`, and check it with:
  cd "%s" && lake env lean "<absolute path to verify.lean>"
Fix the file until Lean accepts it. State in proof.md what Lean checked and what it did not. Keep the mathematical proof; Lean is for the finite computational skeleton, not a replacement for the general argument.""" % (LEAN_PROJECT, LEAN_PROJECT)


def log(msg):
    print("%s  %s" % (time.strftime("%H:%M:%S"), msg), flush=True)


def read_auth():
    cfg = {}
    if os.path.isfile(AUTH_SETTINGS):
        cfg = json.load(open(AUTH_SETTINGS, encoding="utf-8")).get("env", {})
    token = (os.environ.get("ANTHROPIC_AUTH_TOKEN") or os.environ.get("ANTHROPIC_API_KEY")
             or cfg.get("ANTHROPIC_AUTH_TOKEN") or cfg.get("ANTHROPIC_API_KEY"))
    base = (os.environ.get("ANTHROPIC_BASE_URL") or cfg.get("ANTHROPIC_BASE_URL")
            or "https://open.bigmodel.cn/api/anthropic")
    if not token:
        raise SystemExit("no ANTHROPIC_AUTH_TOKEN in the environment or %s" % AUTH_SETTINGS)
    return token, base


def prepare(out, problem, model, flash, autocompact, library, library_db="", prefer="", search_cache="",
            page_cache=""):
    ws = os.path.join(out, "workspace")
    cfg = os.path.join(out, "claude-config")
    os.makedirs(ws, exist_ok=True)
    os.makedirs(cfg, exist_ok=True)
    shutil.copy(os.path.join(ROOT, ".claude", "settings.json"), os.path.join(cfg, "settings.json"))
    json.dump({"hasCompletedOnboarding": True, "configVersion": 2, "numStartups": 1},
              open(os.path.join(cfg, ".claude.json"), "w", encoding="utf-8"), indent=1)
    # The clean config keeps the global CLAUDE.md/skills/plugins out of the prompt.
    for stale in ("CLAUDE.md", "agents", "skills", "plugins"):
        p = os.path.join(cfg, stale)
        if os.path.isdir(p):
            shutil.rmtree(p)
        elif os.path.isfile(p):
            os.remove(p)
    # Per-run model routing; the settings file has the same values, the env is the authority.
    env = dict(os.environ)
    token, base = read_auth()
    # A global corpus (HY4_LIBRARY) plus this problem's reference papers (HY4_PREFER); otherwise
    # the per-problem library under HY4_LIBRARY_ROOT.
    if library_db:
        library_env = {"HY4_LIBRARY": os.path.abspath(library_db),
                       "HY4_PREFER": os.path.abspath(prefer) if prefer else "",
                       "HY4_PROBLEM": problem,
                       "HY4_LIBRARY_ROOT": ""}
    else:
        library_env = {"HY4_LIBRARY": "",
                       "HY4_PREFER": "",
                       "HY4_PROBLEM": problem if library else "",
                       "HY4_LIBRARY_ROOT": os.path.abspath(library) if library else ""}
    library_env["HY4_SEARCH_CACHE"] = os.path.abspath(search_cache) if search_cache else ""
    library_env["HY4_PAGE_CACHE"] = os.path.abspath(page_cache) if page_cache else ""
    env.update({
        "ANTHROPIC_AUTH_TOKEN": token,
        "ANTHROPIC_BASE_URL": base,
        "ANTHROPIC_MODEL": model,
        "ANTHROPIC_DEFAULT_OPUS_MODEL": model,
        "ANTHROPIC_DEFAULT_FABLE_MODEL": model,
        "ANTHROPIC_DEFAULT_SONNET_MODEL": flash,
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": flash,
        "CLAUDE_CODE_SUBAGENT_MODEL": model,
        "CLAUDE_CODE_ENABLE_TASKS": "1",
        "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS": "1",
        "CLAUDE_CODE_ALWAYS_ENABLE_EFFORT": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "CLAUDE_CODE_AUTO_COMPACT_WINDOW": str(autocompact),
        # Background Agent calls must not be cut off 600 s after the main turn ends; the run's own
        # --max-minutes deadline bounds the whole process instead.
        "CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS": os.environ.get("HY4_BG_WAIT_CEILING_MS", "0"),
        # The GLM endpoint intermittently returns HTTP 500; the stock client retries 10 times with
        # exponential backoff (~9 min) and a foreground subagent can sit in that loop forever.
        # Fail fast instead, and put a ceiling on a single API request.
        "CLAUDE_CODE_MAX_RETRIES": os.environ.get("HY4_MAX_RETRIES", "5"),
        "API_TIMEOUT_MS": os.environ.get("HY4_API_TIMEOUT_MS", "300000"),
        "CLAUDE_STREAM_FIRST_BYTE_TIMEOUT_MS": os.environ.get("HY4_STREAM_FIRST_BYTE_MS", "120000"),
        "CLAUDE_STREAM_IDLE_TIMEOUT_MS": os.environ.get("HY4_STREAM_IDLE_MS", "180000"),
        "HY4_LEAN_PROJECT": LEAN_PROJECT,
        "CLAUDE_CONFIG_DIR": os.path.abspath(cfg),
        "HY4_VISIT_MODEL": flash.replace("[1m]", ""),
        "PYTHONPATH": ROOT,
    })
    env.update(library_env)
    # Per-run MCP config: no absolute paths are committed; the server is started with this
    # interpreter and this checkout's PYTHONPATH.
    mcp_env = {"PYTHONPATH": ROOT,
               "HY4_LIBRARY_ROOT": os.path.abspath(library) if library else "",
               "HY4_VISIT_MODEL": flash.replace("[1m]", "")}
    # Make the corpus/replay paths explicit in the server config as well as inheriting them.
    mcp_env.update({k: v for k, v in library_env.items() if v})
    mcp_cfg = {"mcpServers": {"search_tools": {
        "type": "stdio", "command": sys.executable, "args": ["-m", "mcp_search.server"],
        "env": mcp_env}}}
    json.dump(mcp_cfg, open(os.path.join(cfg, "mcp.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    return ws, cfg, env


def rewrite_prompt(text):
    # The reference prompt writes to /workspace/proof.md; the run's cwd is the workspace.
    return text.replace("/workspace/proof.md", "proof.md")


def find_session(cfg, session_id):
    hits = glob.glob(os.path.join(cfg, "projects", "*", session_id + ".jsonl"))
    return hits[0] if hits else None


def kill_tree(pid):
    try:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=30)
    except Exception:
        pass


def _pid_alive(pid):
    try:
        out = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid], capture_output=True,
                             text=True, timeout=10).stdout.lower()
        return str(pid) in out and ("python" in out or "claude" in out)
    except Exception:
        return False


def acquire_run_lock():
    """One problem at a time: a second run.py refuses to start while a live run holds the lock."""
    d = os.path.join(ROOT, "runs")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, ".active-run")
    if os.path.isfile(path):
        try:
            old = int(open(path, encoding="utf-8").read().strip())
        except Exception:
            old = None
        if old and old != os.getpid() and _pid_alive(old):
            raise SystemExit("another run is active (pid %d); one problem at a time" % old)
    with open(path, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))
    atexit.register(release_run_lock, path)
    return path


def release_run_lock(path):
    try:
        if open(path, encoding="utf-8").read().strip() == str(os.getpid()):
            os.remove(path)
    except Exception:
        pass


def _agent_state(path):
    """(unfinished Agent tool_use ids, count of local_agent task_progress events)."""
    pending, done, progress = set(), set(), 0
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                if d.get("type") == "assistant":
                    for b in d.get("message", {}).get("content", []):
                        if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "Agent":
                            pending.add(b.get("id"))
                elif d.get("type") == "user":
                    m = d.get("message")
                    if isinstance(m, dict):
                        for b in m.get("content", []):
                            if isinstance(b, dict) and b.get("type") == "tool_result":
                                done.add(b.get("tool_use_id"))
                elif d.get("type") == "system" and d.get("subtype") == "task_progress":
                    if d.get("subagent_type"):
                        progress += 1
    except Exception:
        return set(), 0
    return pending - done, progress


def wait_with_watchdog(proc, stream_path, deadline, stall_seconds):
    """Wait for the child; kill it if a foreground subagent stops making tool progress.

    The GLM endpoint sometimes returns HTTP 500 in a retry storm.  The stock client retries with
    exponential backoff (up to ten times, ~9 minutes), and a foreground Agent has no deadline of
    its own: the main turn waits forever.  This watchdog notices that the subagent has produced no
    task_progress event for `stall_seconds` and terminates the run, leaving proof.md behind.
    """
    status = "ok"
    last_progress, last_progress_t = 0, time.time()
    last_pending = set()
    while True:
        if proc.poll() is not None:
            break
        now = time.time()
        if now >= deadline:
            status = "timeout"
            kill_tree(proc.pid)
            break
        if stall_seconds:
            pending, progress = _agent_state(stream_path)
            if pending != last_pending:
                last_pending, last_progress_t = set(pending), now
            if progress != last_progress:
                last_progress, last_progress_t = progress, now
            if pending and now - last_progress_t > stall_seconds:
                status = "stalled"
                print("watchdog: agent %s made no progress for %.0f s; stopping the run" % (
                    ",".join(sorted(pending)), now - last_progress_t), flush=True)
                kill_tree(proc.pid)
                break
        time.sleep(10)
    try:
        proc.wait(timeout=30)
    except Exception:
        pass
    return status


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--problem", default="HYM001")
    ap.add_argument("--out", default="")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--flash", default=DEFAULT_FLASH)
    ap.add_argument("--max-minutes", type=float, default=90)
    ap.add_argument("--agent-stall-minutes", type=float, default=10.0,
                    help="stop the run if a foreground Agent makes no tool progress for this long "
                         "(0 disables); guards against GLM 500 retry storms")
    ap.add_argument("--effort", default="max", choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--no-task-prompt", action="store_true", help="do not append the task-list harness note")
    ap.add_argument("--lean", action="store_true",
                    help="optional extra: require a verify.lean and check it with Lean 4 + Mathlib "
                         "(off by default; not part of the default reproduction)")
    ap.add_argument("--autocompact", type=int, default=200000)
    ap.add_argument("--library", default=DEFAULT_LIBRARY)
    ap.add_argument("--library-db", default="", help="global corpus library.sqlite (overrides --library)")
    ap.add_argument("--prefer", default=DEFAULT_PREFER,
                    help="JSON pid -> [arxiv ids] for this problem's papers in the global corpus")
    ap.add_argument("--no-library", action="store_true")
    ap.add_argument("--search-cache", default="",
                    help="reference search-result replay cache (default: library/search_cache/<PID>.json)")
    ap.add_argument("--no-search-cache", action="store_true")
    ap.add_argument("--page-cache", default="",
                    help="reference opened-page/visit replay cache (default: library/page_cache/<PID>.json)")
    ap.add_argument("--no-page-cache", action="store_true")
    ap.add_argument("--no-compare", action="store_true")
    ap.add_argument("--skip-done", action="store_true")
    ap.add_argument("--resume", default="",
                    help="resume an existing session id found under --out/claude-config")
    a = ap.parse_args()
    if not CLAUDE_EXE or not os.path.isfile(CLAUDE_EXE):
        raise SystemExit("claude executable not found; set CLAUDE_EXE to the native claude.exe")
    if a.lean and not LEAN_PROJECT:
        raise SystemExit("--lean needs HY4_LEAN_PROJECT pointing at a Lean 4 + Mathlib project")
    acquire_run_lock()

    pid = a.problem
    out = os.path.abspath(a.out or os.path.join(ROOT, "runs", pid))
    if a.skip_done and os.path.isfile(os.path.join(out, "trajectory.json")):
        log("%s already has a trajectory; skipped" % pid)
        return
    os.makedirs(out, exist_ok=True)
    if a.resume:
        prompt = RESUME_PROMPT
    else:
        prompt = open(os.path.join(ROOT, "problems", pid + ".prompt.txt"), encoding="utf-8").read()
        prompt = rewrite_prompt(prompt)
    cache = a.search_cache or os.path.join(ROOT, "library", "search_cache", pid + ".json")
    if a.no_search_cache or not os.path.isfile(cache):
        cache = ""
    pcache = a.page_cache or os.path.join(ROOT, "library", "page_cache", pid + ".json")
    if a.no_page_cache or not os.path.isfile(pcache):
        pcache = ""
    ws, cfg, env = prepare(out, pid, a.model, a.flash, a.autocompact,
                           "" if a.no_library else a.library,
                           "" if a.no_library else a.library_db,
                           a.prefer if not a.no_library else "", cache, pcache)
    session_id = a.resume or str(uuid.uuid4())
    cmd = [CLAUDE_EXE, "-p", prompt,
           "--model", a.model,
           "--permission-mode", "bypassPermissions",
           "--settings", os.path.join(cfg, "settings.json"),
           "--mcp-config", os.path.join(cfg, "mcp.json"),
           "--strict-mcp-config",
           "--allowedTools", *ALLOWED,
           "--disallowedTools", *DISALLOWED,
           "--effort", a.effort,
           "--autocompact", str(a.autocompact),
           "--output-format", "stream-json",
           "--verbose",
           "--name", "hy4-" + pid]
    if a.resume:
        cmd += ["--resume", a.resume]
    else:
        cmd += ["--session-id", session_id]
    extra = []
    if not a.no_task_prompt:
        extra.append(TASK_HARNESS)
    # These two notes are part of the default harness, not a switch: the model decides whether to
    # delegate on a given problem, but it always sees the delegation and source-reading policy.
    extra.append(DELEGATION_POLICY)
    extra.append(SOURCE_POLICY)
    if a.lean:
        extra.append(LEAN_POLICY)
    if extra:
        cmd += ["--append-system-prompt", "\n\n".join(extra)]
    log("running %s%s (model %s, flash %s, %d min, search cache %s, page cache %s)" % (
        pid, " [resume %s]" % a.resume if a.resume else "",
        a.model, a.flash, a.max_minutes, "on" if cache else "off", "on" if pcache else "off"))
    t0 = time.time()
    stream_path = os.path.join(out, "stream_resume.jsonl" if a.resume else "stream.jsonl")
    stream = open(stream_path, "w", encoding="utf-8")
    err = open(os.path.join(out, "run.log"), "a" if a.resume else "w", encoding="utf-8")
    proc = subprocess.Popen(cmd, cwd=ws, env=env, stdout=stream, stderr=err,
                            stdin=subprocess.DEVNULL)
    status = wait_with_watchdog(
        proc, stream_path,
        deadline=t0 + a.max_minutes * 60,
        stall_seconds=max(0.0, a.agent_stall_minutes * 60) if a.agent_stall_minutes else 0)
    try:
        stream.close()
        err.close()
    except Exception:
        pass
    duration = time.time() - t0
    if proc.returncode not in (0, None) and status == "ok":
        status = "error"
    log("%s finished in %.1f min, status %s, rc %s" % (pid, duration / 60, status, proc.returncode))

    # The final text and token usage from the stream's result line.
    final, usage = "", {}
    try:
        for line in open(stream_path, encoding="utf-8", errors="replace"):
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get("type") == "result":
                final = d.get("result") or ""
                usage = d.get("usage") or {}
    except Exception:
        pass
    if final:
        open(os.path.join(out, "final_response.md"), "w", encoding="utf-8").write(final)
    proof = os.path.join(ws, "proof.md")
    submitted = os.path.isfile(proof) and os.path.getsize(proof) > 1500
    if os.path.isfile(proof):
        shutil.copy(proof, os.path.join(out, "final_answer.md"))

    session = find_session(cfg, session_id)
    if session:
        open(os.path.join(out, "session_path.txt"), "w", encoding="utf-8").write(session)
        subprocess.run([sys.executable, os.path.join(ROOT, "cc_to_trajectory.py"),
                        "--session", session, "--out", out, "--problem", pid], check=False)
    else:
        log("WARNING: no session JSONL found under %s/projects" % cfg)
        json.dump({"variant": "claude-code", "problem_id": pid, "model": a.model,
                   "status": status, "submitted_answer": submitted,
                   "duration_seconds": round(duration, 1), "session_id": session_id},
                  open(os.path.join(out, "metadata.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
    # Optional Lean 4 check (--lean); not part of the reproduction.
    lean_result = {"checked": False}
    lean_file = os.path.join(ws, "verify.lean")
    if a.lean and os.path.isfile(lean_file):
        lj = os.path.join(out, "lean.json")
        subprocess.run([sys.executable, os.path.join(ROOT, "lean_verify", "run_lean.py"),
                        "--file", lean_file, "--out", lj], check=False)
        try:
            lean_result = json.load(open(lj, encoding="utf-8"))
            lean_result["checked"] = True
        except Exception as e:
            lean_result = {"checked": True, "ok": False, "error": str(e)}
        log("lean: %s" % ("ok" if lean_result.get("ok") else "FAILED"))
    # Merge the run-level facts into metadata.json.
    mp = os.path.join(out, "metadata.json")
    meta = json.load(open(mp, encoding="utf-8")) if os.path.isfile(mp) else {}
    meta.update({"variant": "claude-code", "problem_id": pid, "model": a.model, "flash": a.flash,
                 "status": status, "submitted_answer": submitted,
                 "duration_seconds": round(duration, 1), "session_id": session_id,
                 "resumed_from": a.resume or None,
                 "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                 "lean": lean_result,
                 "tokens": meta.get("tokens") or {"prompt": usage.get("input_tokens", 0),
                                                  "completion": usage.get("output_tokens", 0),
                                                  "reasoning": 0}})
    json.dump(meta, open(mp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    log("run summary: %s" % json.dumps({k: meta.get(k) for k in
                                        ("model_calls", "tool_calls", "subagents", "tokens", "status")},
                                       ensure_ascii=False))

    if not a.no_compare and os.path.isfile(os.path.join(out, "trajectory.json")):
        ref = os.path.join(DATASET, pid, "pass_01")
        if os.path.isdir(ref):
            sys.path.insert(0, ROOT)
            import compare
            compare.report(out, ref, append=False)


if __name__ == "__main__":
    main()

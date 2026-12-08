# -*- coding: utf-8 -*-
"""Run a list of problems strictly one at a time: backfill, run, judge.

    python scripts/run_batch.py HYM006 HYM052 HYM109 HYM040 HYM015

It waits for `runs/.active-run` to clear before the first problem (so it can be queued while
another run is finishing), then for each problem:
  1. build_library.py --backfill --problem <pid>   (full text for that problem's papers)
  2. run.py ... --no-lean is NOT set: the agent must leave a Lean-checked verify.lean
  3. judge.py
The run.py lock makes a second concurrent run impossible even if this script is started twice.
"""
import argparse
import os
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def alive(pid):
    try:
        out = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid], capture_output=True,
                             text=True, timeout=10).stdout.lower()
        return str(pid) in out and ("python" in out or "claude" in out)
    except Exception:
        return False


def wait_lock():
    path = os.path.join(ROOT, "runs", ".active-run")
    while os.path.isfile(path):
        try:
            pid = int(open(path, encoding="utf-8").read().strip())
        except Exception:
            pid = None
        if not pid or not alive(pid):
            break
        print("waiting for active run pid %d ..." % pid, flush=True)
        time.sleep(30)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("problems", nargs="+")
    ap.add_argument("--out-root", default=os.path.join(ROOT, "runs", "batch10"))
    ap.add_argument("--library-db", default=os.path.join(ROOT, "library", "GLOBAL_P1", "library.sqlite"))
    ap.add_argument("--prefer", default=os.path.join(ROOT, "data", "reference_pass01.json"))
    ap.add_argument("--max-minutes", type=float, default=180)
    ap.add_argument("--effort", default="high")
    ap.add_argument("--lanes", type=int, default=4)
    a = ap.parse_args()
    os.makedirs(a.out_root, exist_ok=True)
    wait_lock()
    for pid in a.problems:
        out = os.path.join(a.out_root, pid)
        print("\n===== %s =====" % pid, flush=True)
        rc = subprocess.run([sys.executable, os.path.join(ROOT, "build_library.py"),
                             "--backfill", "--db", a.library_db, "--problem", pid,
                             "--lanes", str(a.lanes), "--log-every", "50"]).returncode
        if rc != 0:
            print("backfill %s returned %d; continuing" % (pid, rc), flush=True)
        rc = subprocess.run([sys.executable, os.path.join(ROOT, "run.py"),
                             "--problem", pid, "--out", out,
                             "--library-db", a.library_db, "--prefer", a.prefer,
                             "--effort", a.effort, "--max-minutes", str(a.max_minutes),
                             "--agent-stall-minutes", "10"]).returncode
        if rc != 0:
            print("run %s returned %d" % (pid, rc), flush=True)
        subprocess.run([sys.executable, os.path.join(ROOT, "judge.py"), out], check=False)
    print("\nbatch done", flush=True)


if __name__ == "__main__":
    main()

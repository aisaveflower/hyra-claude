# -*- coding: utf-8 -*-
"""Check a workspace's `verify.lean` with the local Lean 4 + Mathlib project.

    python lean_verify/run_lean.py --file runs/HYM006/workspace/verify.lean --out runs/HYM006/lean.json

The heavy Mathlib build lives in the project named by `HY4_LEAN_PROJECT`; `lake env lean` reuses
its oleans, so a check costs ~30 s rather than rebuilding Mathlib.  A file containing
`sorry`/`admit` is rejected: it is a statement of intent, not a verification.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8")

DEFAULT_PROJECT = os.environ.get("HY4_LEAN_PROJECT", "").strip()


def check(path, project=DEFAULT_PROJECT, timeout=900):
    if not project:
        return {"ok": False, "error": "set HY4_LEAN_PROJECT to a Lean 4 + Mathlib project"}
    try:
        text = open(path, encoding="utf-8", errors="replace").read()
    except Exception as e:
        return {"ok": False, "error": "cannot read %s: %s" % (path, e)}
    for word in ("sorry", "admit"):
        if re.search(r"\b%s\b" % word, text):
            return {"ok": False, "error": "verify.lean contains `%s`; that is not a check" % word}
    lake = shutil.which("lake") or os.path.join(os.path.expanduser("~"), ".elan", "bin", "lake.exe")
    if not os.path.isfile(lake) and not shutil.which(lake):
        return {"ok": False, "error": "lake not found"}
    try:
        p = subprocess.run([lake, "env", "lean", os.path.abspath(path)],
                           cwd=project, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "lean timed out after %d s" % timeout}
    except Exception as e:
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
    return {"ok": p.returncode == 0, "returncode": p.returncode,
            "project": project,
            "stdout": (p.stdout or "")[-4000:], "stderr": (p.stderr or "")[-4000:],
            "file": os.path.abspath(path)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", required=True)
    ap.add_argument("--out", default="")
    ap.add_argument("--project", default=DEFAULT_PROJECT)
    ap.add_argument("--timeout", type=int, default=900)
    a = ap.parse_args()
    result = check(a.file, a.project, a.timeout)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        json.dump(result, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps(result, ensure_ascii=False)[:2000])
    raise SystemExit(0 if result.get("ok") else 1)


if __name__ == "__main__":
    main()

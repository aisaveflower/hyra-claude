# -*- coding: utf-8 -*-
"""Fetch/extract the public Hy4 reference dataset (hymath52-hy4-trajectories).

    python scripts/fetch_dataset.py --zip path/to/hymath52-hy4-trajectories-public.zip
    python scripts/fetch_dataset.py --url https://.../hymath52-hy4-trajectories-public.zip

The zip is large (~700 MB); it is not committed.  After extraction the script prints the
value to export as HY4_DATASET, e.g.

    export HY4_DATASET=$PWD/data/hymath52-hy4-trajectories/problems

`compare.py`, `judge.py`, `run.py`, `run_set.py`, `test_search_soak.py`, `build_library.py`,
`build_search_cache.py` and `build_page_cache.py` all read HY4_DATASET when it is set.
"""
import argparse
import hashlib
import os
import sys
import urllib.request
import zipfile

sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def download(url, dest):
    print("downloading %s" % url, flush=True)
    tmp = dest + ".part"
    with urllib.request.urlopen(url) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if total and done % (50 << 20) < (1 << 20):
                print("  %.0f / %.0f MB" % (done / 1e6, total / 1e6), flush=True)
    os.replace(tmp, dest)
    return dest


def verify(zip_path):
    sums = os.path.join(os.path.dirname(zip_path), "SHA256SUMS")
    if not os.path.isfile(sums):
        return
    name = os.path.basename(zip_path)
    want = None
    for line in open(sums, encoding="utf-8", errors="replace"):
        parts = line.split()
        if len(parts) >= 2 and os.path.basename(parts[-1]) == name:
            want = parts[0].lower()
            break
    if not want:
        return
    h = hashlib.sha256()
    with open(zip_path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    got = h.hexdigest()
    print("sha256 %s" % ("OK" if got == want else "MISMATCH: %s != %s" % (got, want)), flush=True)


def safe_extract(zip_path, dest):
    base = os.path.abspath(dest)
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            target = os.path.abspath(os.path.join(base, info.filename))
            if target != base and not target.startswith(base + os.sep):
                raise SystemExit("unsafe path in zip: %s" % info.filename)
        z.extractall(base)


def find_problems(dest):
    for root, dirs, files in os.walk(dest):
        if os.path.isdir(os.path.join(root, "HYM001")) and "HYM001" in dirs:
            return root
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", default="", help="path to hymath52-hy4-trajectories-public.zip")
    ap.add_argument("--url", default="", help="URL to the public zip")
    ap.add_argument("--dest", default=os.path.join(ROOT, "data"))
    a = ap.parse_args()
    dest = os.path.abspath(a.dest)
    os.makedirs(dest, exist_ok=True)
    path = os.path.abspath(a.zip) if a.zip else ""
    if not path and a.url:
        path = os.path.join(dest, os.path.basename(a.url.split("?")[0]) or "hymath52-hy4-trajectories-public.zip")
        download(a.url, path)
    if not path or not os.path.isfile(path):
        raise SystemExit("give --zip <file> or --url <zip url>")
    verify(path)
    print("extracting to %s" % dest, flush=True)
    safe_extract(path, dest)
    problems = find_problems(dest)
    if not problems:
        raise SystemExit("could not find the problems/ directory under %s" % dest)
    print("\nHY4_DATASET=%s" % problems, flush=True)
    print("export HY4_DATASET='%s'" % problems, flush=True)


if __name__ == "__main__":
    main()

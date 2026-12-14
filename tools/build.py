#!/usr/bin/env python3
"""Make the two Huddle downloads.

  dist/Huddle-Stats.zip    the stats database and fantasy tools, without hosted leagues or accounts
  dist/Huddle-Leagues.zip  everything, including Huddle-hosted leagues

Run it from anywhere:  python3 tools/build.py   (or --out <folder>)

Huddle Stats is built by leaving out the league code (see core/edition.py), so it can't be turned back
on there. The README is trimmed to match: lines ending in <!-- stats: ... --> are replaced by that
text in Huddle Stats, and <!-- leagues-only --> ... <!-- /leagues-only --> blocks are left out.
"""
import argparse
import datetime as dt
import os
import re
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from core.edition import LEAGUE_FILES, LEAGUE_WEB  # noqa: E402

SKIP_DIRS = {".git", ".github", "data", "dist", "__pycache__", ".venv", "node_modules"}
SKIP_FILES = {".gitignore", ".gitattributes", ".DS_Store"}
NAMES = {"stats": "Huddle Stats", "leagues": "Huddle Leagues"}


def source_files():
    """The files that make up Huddle: what git tracks, or (without git) everything but data and build folders."""
    try:
        out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split("\n")
        files = [f for f in out if f]
    except (OSError, subprocess.CalledProcessError):
        files = []
        for d, dirs, names in os.walk(ROOT):
            dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
            files += [os.path.relpath(os.path.join(d, n), ROOT).replace(os.sep, "/") for n in names]
    keep = []
    for f in files:
        parts = f.split("/")
        if parts[0] in SKIP_DIRS or parts[-1] in SKIP_FILES or "__pycache__" in parts or not os.path.isfile(os.path.join(ROOT, f)):
            continue
        keep.append(f)
    return sorted(keep)


def readme_for(text, kind):
    out = []
    skipping = False
    for line in text.split("\n"):
        mark = line.strip()
        if mark == "<!-- leagues-only -->":
            skipping = kind == "stats"
            continue
        if mark == "<!-- /leagues-only -->":
            skipping = False
            continue
        if skipping:
            continue
        m = re.search(r"\s*<!-- stats:(.*?)-->\s*$", line)
        if m:
            if kind == "stats":
                alt = m.group(1).rstrip()
                if not alt.strip():
                    continue  # this line is Leagues-only
                line = alt[1:] if alt.startswith(" ") else alt
            else:
                line = line[:m.start()].rstrip()
        out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out))


def page_for(text, kind):
    if kind == "stats":  # show the right name before the app has loaded
        text = text.replace("<title>Huddle</title>", "<title>Huddle Stats</title>")
        text = text.replace('<div class="brand-name">Huddle</div>', '<div class="brand-name">Huddle Stats</div>')
    return text


def version():
    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        sha = "unknown"
    return f"{dt.date.today().isoformat()} ({sha})"


def build(kind, out_dir):
    leave_out = set(LEAGUE_FILES) | set(LEAGUE_WEB) if kind == "stats" else set()
    path = os.path.join(out_dir, f"Huddle-{kind.capitalize()}.zip")
    files = [f for f in source_files() if f not in leave_out and not (kind == "stats" and f.startswith("tools/"))]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            src = os.path.join(ROOT, f)
            info = zipfile.ZipInfo(f, date_time=dt.datetime.now().timetuple()[:6])
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o755 if f.endswith(".sh") else 0o644) << 16
            with open(src, "rb") as fh:
                data = fh.read()
            if f == "README.md":
                data = readme_for(data.decode("utf-8"), kind).encode("utf-8")
            elif f == "web/index.html":
                data = page_for(data.decode("utf-8"), kind).encode("utf-8")
            z.writestr(info, data)
        z.writestr("BUILD.txt", f"{NAMES[kind]}, built {version()}\n")
    missing = [f for f in leave_out if f in files]
    assert not missing, missing
    return path, len(files)


def main():
    ap = argparse.ArgumentParser(description="Make dist/Huddle-Stats.zip and dist/Huddle-Leagues.zip")
    ap.add_argument("--out", default=os.path.join(ROOT, "dist"))
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    for kind in ("stats", "leagues"):
        path, n = build(kind, args.out)
        print(f"{NAMES[kind]:15} {n:3} files  {os.path.getsize(path) / 1024:6.0f} KB  {path}")


if __name__ == "__main__":
    main()

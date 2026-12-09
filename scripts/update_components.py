#!/usr/bin/env python3
"""Finds new versions of each source (components/<kind>/<tag>.yaml) where its `watch` says, and
adds them to its `versions` with their download address and SHA-256, so Distiller never has to ask
GitHub or Homebrew itself. Run by the Update components workflow, which opens one pull request per
source for a maintainer to review.

Only versions newer than the newest one listed are added (a source that lists none gets its newest
--seed versions). The SHA-256 is GitHub's published digest or Homebrew's checksum when there is one;
otherwise the file is downloaded and hashed (never opened or run).

    python scripts/update_components.py                 # show what's new
    python scripts/update_components.py --write         # add it to the files
    python scripts/update_components.py --write --open-pull-requests   # in CI: one PR per source
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

import components as rules
from common import ROOT, load_yaml

USER_AGENT = "distiller-recipes-update-components"
MAX_DOWNLOAD = 2 * 1024 * 1024 * 1024  # bytes hashed at most for a file without a published checksum
BRANCH_PREFIX = "update/"


def get_json(url: str) -> object:
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    token = os.environ.get("GITHUB_TOKEN")
    if token and url.startswith("https://api.github.com/"):
        headers["Authorization"] = f"Bearer {token}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as response:
        return json.load(response)


def sha256_of_download(url: str) -> str:
    digest = hashlib.sha256()
    size = 0
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=300) as response:
        while chunk := response.read(1 << 20):
            size += len(chunk)
            if size > MAX_DOWNLOAD:
                raise RuntimeError(f"{url} is larger than {MAX_DOWNLOAD >> 30} GB")
            digest.update(chunk)
    return digest.hexdigest()


def discover(source: dict, fetch=get_json) -> list[dict]:
    """Every version the watched place offers: {version, url, sha256 (or None), published (or None)}."""
    watch = source["watch"]
    found: list[dict] = []
    if "github_release" in watch:
        repository, pattern = watch["github_release"]["repository"], re.compile(watch["github_release"]["asset"])
        # A release pattern: the version is in the release's tag, not the file's name.
        tag_pattern = re.compile(watch["github_release"]["release"]) if "release" in watch["github_release"] else None
        for release in fetch(f"https://api.github.com/repos/{repository}/releases?per_page=100"):
            if release.get("draft") or release.get("prerelease"):
                continue
            tag_match = tag_pattern.search(release.get("tag_name", "")) if tag_pattern else None
            if tag_pattern and not tag_match:
                continue
            for asset in release.get("assets", []):
                match = pattern.search(asset["name"])
                if not match:
                    continue
                digest = asset.get("digest") or ""
                found.append({
                    "version": (tag_match or match).group(1),
                    "url": asset["browser_download_url"],
                    "sha256": digest.removeprefix("sha256:") if digest.startswith("sha256:") else None,
                    "published": (asset.get("created_at") or release.get("published_at") or "")[:10] or None,
                })
    elif "github_tag" in watch:
        repository, pattern = watch["github_tag"]["repository"], re.compile(watch["github_tag"]["tag"])
        for tag in fetch(f"https://api.github.com/repos/{repository}/tags?per_page=100"):
            match = pattern.search(tag["name"])
            if match:
                found.append({"version": match.group(1), "url": f"https://github.com/{repository}/archive/refs/tags/{tag['name']}.tar.gz",
                              "sha256": None, "published": None})
    elif "homebrew" in watch:
        if "cask" in watch["homebrew"]:
            data = fetch(f"https://formulae.brew.sh/api/cask/{watch['homebrew']['cask']}.json")
            version, url, sha256 = data["version"], data["url"], data.get("sha256")
        else:
            data = fetch(f"https://formulae.brew.sh/api/formula/{watch['homebrew']['formula']}.json")
            version, url, sha256 = data["versions"]["stable"], data["urls"]["stable"]["url"], data["urls"]["stable"].get("checksum")
        if sha256 in (None, "", "no_check"):
            sha256 = None
        found.append({"version": version, "url": url, "sha256": sha256, "published": None})
    # One entry per version (the first seen: releases come newest first).
    unique: dict[str, dict] = {}
    for entry in found:
        unique.setdefault(entry["version"], entry)
    return list(unique.values())


def new_versions(source: dict, offered: list[dict], seed: int = 1) -> tuple[list[dict], list[str]]:
    """(versions to add, oldest first; problems with what's offered)."""
    problems: list[str] = []
    prefix = rules.allowed_url_prefix(source)
    usable = []
    for entry in offered:
        if not rules.VERSION.match(entry["version"]):
            problems.append(f"skipped {entry['version']!r}: not a version")
        elif not entry["url"].startswith("https://") or (prefix and not entry["url"].startswith(prefix)):
            problems.append(f"skipped {entry['version']}: {entry['url']} isn't under {prefix or 'https://'}")
        elif entry["sha256"] is not None and not re.fullmatch(r"[0-9a-f]{64}", entry["sha256"]):
            problems.append(f"skipped {entry['version']}: checksum {entry['sha256']!r} isn't a SHA-256")
        else:
            usable.append(entry)
    usable.sort(key=lambda entry: rules.version_key(entry["version"]))
    listed = [entry["version"] for entry in source["versions"]]
    if listed:
        latest = rules.version_key(rules.newest(listed))
        return [entry for entry in usable if rules.version_key(entry["version"]) > latest], problems
    return usable[-seed:] if seed > 0 else [], problems


def quoted(value: str) -> str:
    """A YAML single-quoted string, so 11.20 stays the text "11.20" rather than a number."""
    return "'" + value.replace("'", "''") + "'"


def append_versions(text: str, entries: list[dict]) -> str:
    """Adds entries to the end of the file's versions list (always its last key), keeping the rest
    of the file as written."""
    lines = []
    for entry in entries:
        lines.append(f"  - version: {quoted(entry['version'])}")
        lines.append(f"    url: {entry['url']}")
        lines.append(f"    sha256: {entry['sha256']}")
        if entry.get("published"):
            lines.append(f"    published: {quoted(entry['published'])}")
    body = "\n".join(lines) + "\n"
    stripped = text.rstrip("\n")
    if re.search(r"^versions: *\[\] *$", stripped, flags=re.MULTILINE):
        return re.sub(r"^versions: *\[\] *$", "versions:", stripped, count=1, flags=re.MULTILINE) + "\n" + body
    if not re.search(r"^versions:", stripped, flags=re.MULTILINE):
        return stripped + "\nversions:\n" + body
    return stripped + "\n" + body


def git(*arguments: str, capture: bool = False) -> str:
    result = subprocess.run(["git", *arguments], cwd=ROOT, check=True, text=True, capture_output=capture)
    return result.stdout if capture else ""


def open_pull_requests(changed: dict[Path, tuple[dict, list[dict], str]], base: str) -> None:
    """One branch and pull request per changed source, from the base branch, unless one is
    already open for it (it's updated by the next run after that one is merged)."""
    open_heads = json.loads(subprocess.run(
        ["gh", "pr", "list", "--state", "open", "--limit", "200", "--json", "headRefName"],
        cwd=ROOT, check=True, text=True, capture_output=True).stdout)
    open_heads = {pr["headRefName"] for pr in open_heads}
    for path, (source, added, new_text) in changed.items():
        stem = f"{BRANCH_PREFIX}{source['kind']}/{source['tag']}-"
        if any(head.startswith(stem) for head in open_heads):
            print(f"{source['tag']}: a pull request is already open; skipped")
            continue
        newest = added[-1]["version"]
        branch = f"{stem}{newest}"
        relative = str(path.relative_to(ROOT))
        git("checkout", "--quiet", "-B", branch, f"origin/{base}")
        path.write_text(new_text)
        git("add", relative)
        versions = ", ".join(entry["version"] for entry in added)
        git("commit", "--quiet", "-m", f"{source['name']}: add {versions}")
        git("push", "--quiet", "origin", f"HEAD:refs/heads/{branch}")
        rows = "\n".join(
            f"| {entry['version']} | {entry['url']} | `{entry['sha256']}` ({entry['checksum_from']}) |" for entry in added)
        body = (
            f"New versions of **{source['name']}** (`{relative}`), found by the Update components workflow.\n\n"
            "| Version | Download | SHA-256 |\n| --- | --- | --- |\n" + rows + "\n\n"
            "Before merging, check that the publisher and repository are still the expected ones and that each file is the "
            "build it claims to be. Once merged, Distiller offers these versions and downloads them only if they match the checksum.\n\n"
            "Pull requests opened by this workflow don't start the Validate workflow; it validated the files itself. "
            "Close and reopen this pull request to run Validate as well.\n")
        subprocess.run(["gh", "pr", "create", "--base", base, "--head", branch, "--title", f"{source['name']}: add {versions}",
                        "--body", body], cwd=ROOT, check=True)
        git("checkout", "--quiet", base)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--write", action="store_true", help="add new versions to the source files")
    parser.add_argument("--open-pull-requests", action="store_true", help="commit each changed source to its own branch and open a pull request (CI)")
    parser.add_argument("--base", default="main", help="the branch pull requests target")
    parser.add_argument("--only", action="append", default=[], help="only this source tag (repeatable)")
    parser.add_argument("--seed", type=int, default=1, help="versions to add to a source that lists none (newest first)")
    args = parser.parse_args()

    changed: dict[Path, tuple[dict, list[dict], str]] = {}
    failed = False
    for path in sorted(ROOT.glob("components/*/*.yaml")):
        source = load_yaml(path)
        if args.only and source.get("tag") not in args.only:
            continue
        try:
            added, problems = new_versions(source, discover(source), seed=args.seed)
        except Exception as error:  # noqa: BLE001 - one source failing doesn't stop the others
            print(f"{path.relative_to(ROOT)}: couldn't check ({error})", file=sys.stderr)
            failed = True
            continue
        for problem in problems:
            print(f"{path.relative_to(ROOT)}: {problem}", file=sys.stderr)
        if not added:
            print(f"{source['tag']}: up to date")
            continue
        for entry in added:
            entry["checksum_from"] = "published" if entry["sha256"] else "computed by download"
            if entry["sha256"] is None:
                entry["sha256"] = sha256_of_download(entry["url"])
            print(f"{source['tag']}: {entry['version']} {entry['url']} sha256 {entry['sha256']} ({entry['checksum_from']})")
        changed[path] = (source, added, append_versions(path.read_text(), added))

    if args.write or args.open_pull_requests:
        for path, (_, _, text) in changed.items():
            path.write_text(text)
    if args.open_pull_requests and changed:
        # Validate everything as changed before publishing any of it.
        subprocess.run([sys.executable, str(ROOT / "scripts/build_index.py"), "--check"], cwd=ROOT, check=True)
        git("checkout", "--quiet", "--", "components")
        open_pull_requests(changed, args.base)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

"""Shared rules for sources (components/<kind>/<tag>.yaml): version order and the addresses a
source's versions may be downloaded from. Used by build_index.py and update_components.py.
Distiller orders versions the same way (ComponentVersion in the app)."""

from __future__ import annotations

import re

KINDS = ("wine", "graphics", "winetricks", "wrapper", "vulkan")
VERSION = re.compile(r"^[0-9][0-9A-Za-z._-]{0,39}$")


def version_key(version: str) -> tuple:
    """Orders versions part by part (split on '.', '_' and '-'), numbers numerically:
    10.0 < 10.0_1 < 10.0_8 < 11.0 < 11.0_1, and 1.10.3-20230507 < 1.10.3-20250511."""
    parts = re.split(r"[._-]", version)
    return tuple((0, int(part), "") if part.isdigit() else (1, 0, part) for part in parts)


def newest(versions: list[str]) -> str | None:
    return max(versions, key=version_key) if versions else None


def watch_kind(source: dict) -> str:
    return next(iter(source["watch"]))


def allowed_url_prefix(source: dict) -> str | None:
    """Where a version of this source must be downloaded from: the watched GitHub repository's
    releases or tag archives. Homebrew's addresses are whatever its cask or formula says (they're
    checked to be https only)."""
    watch = source["watch"]
    if "github_release" in watch:
        return f"https://github.com/{watch['github_release']['repository']}/releases/download/"
    if "github_tag" in watch:
        return f"https://github.com/{watch['github_tag']['repository']}/archive/refs/tags/"
    return None


def version_pattern(source: dict) -> str | None:
    """The pattern whose first group is the version: a release tag pattern when the source has
    one (its files' names don't carry the version), else the file or tag pattern."""
    watch = source["watch"]
    if "github_release" in watch:
        return watch["github_release"].get("release") or watch["github_release"]["asset"]
    if "github_tag" in watch:
        return watch["github_tag"]["tag"]
    return None

#!/usr/bin/env python3
"""Check that a pull request from a fork only adds or changes games, recipes and reports (and adds sources).

    python scripts/check_pr.py --base origin/main

Pull requests opened from the Distiller app come from the player's fork and should touch
nothing but games/<game>.yaml, recipes/<game>/<recipe>.yaml, reports/<game>/<recipe>/<report>.yaml,
stages/<launcher>/<stage>.yaml, media/<game>/icon.png and media/<game>/<recipe>/<1-3>.jpg. Anything
else (scripts, workflows, the schema) needs a maintainer. The content itself is validated
by build_index.py in the Validate workflow.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

GAME = re.compile(r"^games/[a-z0-9][a-z0-9-]{1,63}\.yaml$")
# A configuration ID: <game slug>-<8 or 12 hex>[-<variant>] (scripts/configuration_id.py).
CONFIGURATION = r"[a-z0-9][a-z0-9-]{1,63}-[0-9a-f]{8}(?:[0-9a-f]{4})?(?:-[1-9][0-9]*)?"
RECIPE = re.compile(rf"^recipes/[a-z0-9][a-z0-9-]{{1,63}}/{CONFIGURATION}\.yaml$")
REPORT = re.compile(rf"^reports/[a-z0-9][a-z0-9-]{{1,63}}/{CONFIGURATION}/[a-z0-9][a-z0-9-]{{1,63}}\.yaml$")
# A game's icon and a recipe's screenshots (up to three) from its community check.
ICON = re.compile(r"^media/[a-z0-9][a-z0-9-]{1,63}/icon\.png$")
SCREENSHOT = re.compile(rf"^media/[a-z0-9][a-z0-9-]{{1,63}}/{CONFIGURATION}/[1-3]\.jpg$")
# A launcher stage (scripts/configuration_id.py, stage_id): <launcher slug>-<8 or 12 hex>.
STAGE = re.compile(r"^stages/[a-z0-9][a-z0-9-]{1,63}/[a-z0-9][a-z0-9-]{1,63}-[0-9a-f]{8}(?:[0-9a-f]{4})?\.yaml$")
# A source for a Wine build, graphics layer or winetricks.
COMPONENT = re.compile(r"^components/(wine|graphics|winetricks|wrapper|vulkan)/[a-z0-9][a-z0-9-]{1,39}\.yaml$")


def stage_kind(path: str) -> str | None:
    """A changed stage's kind (bottle or launch), read from the pull request's copy."""
    try:
        match = re.search(r"^kind:\s*(\w+)", Path(path).read_text(encoding="utf-8"), re.MULTILINE)
    except OSError:
        return None
    return match[1] if match else None


def problems(changes: list[tuple[str, str]], kind_of=stage_kind) -> tuple[list[str], list[str]]:
    """Returns (errors, notices) for (status, path) pairs from `git diff --name-status`."""
    errors: list[str] = []
    notices: list[str] = []
    for status, path in changes:
        kind = status[:1]
        if not any(pattern.match(path) for pattern in (GAME, RECIPE, REPORT, STAGE, ICON, SCREENSHOT, COMPONENT)):
            errors.append(f"{path}: contributions from forks may only change games/, recipes/, stages/ and reports/ YAML files, "
                          "add a game's media/<game>/icon.png or a recipe's media/<game>/<recipe>/<1-3>.jpg screenshots, "
                          "and add a source as components/<wine|graphics|winetricks|wrapper|vulkan>/<tag>.yaml.")
        elif COMPONENT.match(path) and kind != "A":
            errors.append(f"{path}: contributions from forks can only add sources; changing or removing one (new versions come from the Update components workflow) needs a maintainer.")
        elif COMPONENT.match(path):
            notices.append(f"{path}: a new source, a program that runs on players' Macs. Check the publisher and repository, "
                           "the licence, that it's complete (or names libraries_from), contains_d3dmetal, and that each listed version's file is the build it claims to be.")
        elif kind == "D" and SCREENSHOT.match(path):
            notices.append(f"{path}: removes a screenshot (a revision that shares fewer).")
        elif kind == "D":
            errors.append(f"{path}: contributions from forks can't delete files. Ask a maintainer.")
        elif kind not in ("A", "M"):
            errors.append(f"{path}: unexpected change type {status}.")
        elif STAGE.match(path) and kind_of(path) == "bottle":
            notices.append(f"{path}: {'a new' if kind == 'A' else 'changes a'} bottle stage. Every game that uses it shares its bottle, so the maintainer reviews it: "
                           "the launcher's official installer, its Wine and graphics, and every Windows setting.")
        elif STAGE.match(path) and kind == "M":
            notices.append(f"{path}: changes a launch stage's description (its content can't change without a new ID).")
        elif kind == "M" and RECIPE.match(path):
            notices.append(f"{path}: changes an existing recipe. Check that its authors agree, or ask for a fork with forked_from.")
        elif kind == "M" and GAME.match(path):
            notices.append(f"{path}: changes an existing game's details. Check the official installer link especially.")
        elif kind == "M" and ICON.match(path):
            notices.append(f"{path}: replaces the game's icon.")
        elif kind in ("A", "M") and SCREENSHOT.match(path):
            notices.append(f"{path}: a screenshot. Check that it shows the game and nothing personal.")
    return errors, notices


def changed_files(base: str) -> list[tuple[str, str]]:
    output = subprocess.run(
        ["git", "diff", "--name-status", "--no-renames", f"{base}...HEAD"],
        check=True, capture_output=True, text=True,
    ).stdout
    changes = []
    for line in output.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            changes.append((parts[0], parts[-1]))
    return changes


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", required=True, help="the branch the pull request targets, such as origin/main")
    args = parser.parse_args()

    changes = changed_files(args.base)
    errors, notices = problems(changes)
    for notice in notices:
        print(f"::warning::{notice}")
    for error in errors:
        print(f"::error::{error}")
    if errors:
        return 1
    print(f"OK: {len(changes)} changed file(s), all games, recipes, stages, reports or pictures.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

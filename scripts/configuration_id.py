#!/usr/bin/env python3
"""Configuration IDs: the ID of a recipe is made from what defines it, never typed.

A game (games/<slug>.yaml) has configurations: ways to run it, each a mix of a Wine
distribution and version, a graphics layer and version, winetricks components and, optionally,
the Macs it's built for. A configuration's ID is the game's slug and a short hash of those:

    <slug>-<8 hex>          guild-wars-2-3f9a1c07
    <slug>-<8 hex>-<n>      a variant (n >= 2): the same configuration with other settings
                            (launch options, environment, registry, DLL overrides…)

A recipe for a game that a launcher installs (schema 5) has no stack of its own: it lists
`stages` (stages/<slug>/<stage-id>.yaml), the first of which defines the bottle. Its seed
takes Wine, graphics and winetricks from that bottle stage and adds a `stages=` line naming
every stage it uses, so the same game under two Steam setups is two configurations. Recipes
without stages keep exactly the seed they had.

A stage's ID is its launcher's slug and a short hash of its canonical content (`stage_id`):

    <slug>-<8 hex>          steam-3f9a1c07

The same configuration made on any Mac gets the same ID, so players' recipes find each other.
Should two different configurations of one game share the first 8 hex characters, the later
one uses 12 (build_index.py enforces that the longer form is used only then).

The seed is a fixed, line-based text, so the Distiller app (ConfigurationID.swift) computes
exactly the same bytes; keep the two in step. scripts/configuration-id-vectors.json holds
test vectors both sides check (regenerate with `python scripts/configuration_id.py --vectors`).

    python scripts/configuration_id.py recipes/<slug>/<file>.yaml   # prints the ID it should have
    python scripts/configuration_id.py --stage stages/<slug>/<file>.yaml
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

SEED_VERSION = 1
SHORT, LONG = 8, 12
# The order target fields appear in the seed (only those present).
TARGET_FIELDS = ["min_memory_gb", "max_memory_gb", "chip_tier", "min_gpu_cores"]
TIERS = ["Base", "Pro", "Max", "Ultra"]


def winetricks(recipe: dict) -> list[str]:
    """Every winetricks component the recipe installs: prefix.winetricks and winetricks steps
    (not hardware overlays), lowercased, once each, sorted."""
    verbs = set(v.lower() for v in (recipe.get("prefix") or {}).get("winetricks") or [])
    for step in recipe.get("install") or []:
        verbs.update(v.lower() for v in step.get("winetricks") or [])
    return sorted(verbs)


def target_text(target: dict | None) -> str:
    target = target or {}
    parts = []
    for key in TARGET_FIELDS:
        if key not in target:
            continue
        value = target[key]
        if key == "chip_tier":
            tiers = [value] if isinstance(value, str) else list(value)
            value = "|".join(sorted(set(tiers), key=lambda t: TIERS.index(t) if t in TIERS else len(TIERS)))
        parts.append(f"{key}:{value}")
    return ",".join(parts)


def bottle_stage_ref(recipe: dict) -> str | None:
    """`<slug>/<stage-id>` of the stage that defines a staged recipe's bottle (its first)."""
    stages = recipe.get("stages") or []
    return stages[0]["uses"] if stages else None


def seed(recipe: dict, stages: dict[str, dict] | None = None) -> str:
    """The configuration's seed. A staged recipe needs `stages`: every stage it uses, by
    `<slug>/<stage-id>`; its bottle comes from the first."""
    uses = [stage["uses"] for stage in recipe.get("stages") or []]
    source = recipe
    if uses:
        if stages is None or uses[0] not in stages:
            raise KeyError(f"stage {uses[0]} is needed for the configuration ID")
        source = stages[uses[0]]
    stack = source["stack"]
    runner = stack["runner"]
    lines = [
        f"distiller-configuration {SEED_VERSION}",
        f"game={recipe['game']['slug']}",
        f"wine={runner.get('source') or runner['family']}",
        f"wine_version={runner.get('version', '')}",
        f"graphics={stack['graphics']}",
        f"graphics_version={stack.get('graphics_version', '')}",
        f"winetricks={','.join(winetricks(source))}",
        f"target={target_text(recipe.get('target'))}",
    ]
    # A Direct3D wrapper and a Vulkan driver (schema 6) change the configuration; recipes
    # without them keep their IDs.
    for key in ("wrapper", "vulkan_driver"):
        if stack.get(key):
            version = stack.get(f"{key}_version")
            lines.append(f"{key}={stack[key]}" + (f"@{version}" if version else ""))
    if uses:
        lines.append(f"stages={','.join(uses)}")
    return "\n".join(lines) + "\n"


def digest(recipe: dict, stages: dict[str, dict] | None = None) -> str:
    return hashlib.sha256(seed(recipe, stages).encode("utf-8")).hexdigest()


def configuration_id(recipe: dict, length: int = SHORT, stages: dict[str, dict] | None = None) -> str:
    return f"{recipe['game']['slug']}-{digest(recipe, stages)[:length]}"


# Stages: a stage's ID hashes everything in it but these.
STAGE_DESCRIPTIVE = {"id", "name", "notes", "authors"}


def canonical(value) -> str:
    """The canonical text of a YAML value, which the app (StageID.swift) writes byte for byte
    the same: JSON with no spaces, object keys sorted by Unicode code point, strings in UTF-8
    with only `"`, `\\` and control characters escaped (\\b \\f \\n \\r \\t, others as \\u00xx),
    integers in decimal, true, false and null. Fractions aren't allowed (no stage field has one)."""
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "[" + ",".join(canonical(item) for item in value) + "]"
    if isinstance(value, dict):
        return "{" + ",".join(f"{json.dumps(str(key), ensure_ascii=False)}:{canonical(value[key])}" for key in sorted(value, key=str)) + "}"
    raise TypeError(f"{type(value).__name__} values can't be in a stage")


def stage_digest(stage: dict) -> str:
    content = {key: value for key, value in stage.items() if key not in STAGE_DESCRIPTIVE}
    return hashlib.sha256(canonical(content).encode("utf-8")).hexdigest()


def stage_id(stage: dict, length: int = SHORT) -> str:
    return f"{stage['launcher']['slug']}-{stage_digest(stage)[:length]}"


ID_TAIL = re.compile(r"^(?P<hash>[0-9a-f]{12}|[0-9a-f]{8})(?:-(?P<variant>[2-9]|[1-9][0-9]+))?$")


def parse(recipe_id: str, slug: str) -> tuple[str, int] | None:
    """(the hash part, the variant: 1 for the configuration itself) of an ID for the game, or
    None if the ID isn't of the form <slug>-<hash>[-<n>]."""
    prefix = f"{slug}-"
    if not recipe_id.startswith(prefix):
        return None
    match = ID_TAIL.match(recipe_id[len(prefix):])
    if match is None:
        return None
    return match["hash"], int(match["variant"] or 1)


def base(recipe_id: str, slug: str) -> str | None:
    """The configuration an ID belongs to (the ID without its variant number)."""
    parsed = parse(recipe_id, slug)
    return None if parsed is None else f"{slug}-{parsed[0]}"


# Fields that don't change how the game runs, left out when comparing two variants' content.
DESCRIPTIVE = {"id", "name", "authors", "notes", "forked_from"}


def settings(recipe: dict) -> str:
    """A recipe's content without its descriptive fields, for telling whether two variants are
    really the same."""
    return json.dumps({k: v for k, v in recipe.items() if k not in DESCRIPTIVE}, sort_keys=True, ensure_ascii=False)


VECTORS = Path(__file__).resolve().parent / "configuration-id-vectors.json"


def vector_cases() -> list[dict]:
    """Recipes covering every part of the seed, for the app's tests to check it computes the
    same seed and ID."""
    def recipe(slug, runner, graphics, **extra):
        data = {"game": {"slug": slug}, "stack": {"runner": runner, "graphics": graphics}}
        if "graphics_version" in extra:
            data["stack"]["graphics_version"] = extra.pop("graphics_version")
        data.update(extra)
        return data
    return [
        recipe("guild-wars-2", {"family": "winehq"}, "dxvk"),
        recipe("guild-wars-2", {"family": "winehq", "source": "wine-staging", "version": "11.21", "min_version": "11.0"}, "dxvk",
               graphics_version="1.10.3-20230507-repack", prefix={"winetricks": ["vcrun2022", "corefonts"]}),
        recipe("guild-wars-2", {"family": "sikarugir", "source": "sikarugir", "version": "10.0_8"}, "d3dmetal",
               prefix={"winetricks": ["corefonts"]}, install=[{"winetricks": ["vcrun2022", "CoreFonts"]}, {"run_windows": {"path": "cache/setup.exe"}}]),
        recipe("example-dx11-game", {"family": "any"}, "dxmt",
               target={"max_memory_gb": 8, "chip_tier": ["Pro", "Base"], "min_gpu_cores": 8}),
        recipe("portal-2", {"family": "crossover"}, "wined3d", target={"min_memory_gb": 32, "chip_tier": "Max"}),
        # Schema 6: a wrapper and a Vulkan driver, pinned and not.
        {"game": {"slug": "guild-wars"}, "stack": {"runner": {"family": "crossover"}, "graphics": "dxmt", "wrapper": "dgvoodoo2", "wrapper_version": "2.87.6"}},
        {"game": {"slug": "guild-wars-2"}, "stack": {"runner": {"family": "winehq"}, "graphics": "dxvk", "vulkan_driver": "moltenvk"}},
    ]


def stage_vector_cases() -> list[dict]:
    """Stages covering the canonical form: nested objects, lists, integers, booleans, Windows
    paths, non-ASCII text and characters JSON escapes."""
    bottle = {
        "schema": 1,
        "kind": "bottle",
        "name": "Left out of the hash",
        "launcher": {"title": "Steam", "slug": "steam", "publisher": "Valve"},
        "installer": {"url": "https://cdn.example.com/SteamSetup.exe", "updates": True, "args": ["/S"]},
        "stack": {"runner": {"family": "sikarugir", "source": "sikarugir", "version": "10.0_8"}, "graphics": "d3dmetal"},
        "prefix": {"windows": "win10", "winetricks": ["vcrun2022", "corefonts"],
                   "registry": [{"key": "HKCU\\Software\\Valve\\Steam", "values": {"SkinV5": {"dword": 1}, "Language": "english"}}]},
        "launch": {"exe": "C:\\Program Files (x86)\\Steam\\steam.exe", "args": ["-nofriendsui"]},
        "games": {"id": "^[0-9]+$", "install": ["steam://install/{id}"], "launch": ["-applaunch", "{id}"]},
    }
    launch = {
        "schema": 1,
        "kind": "launch",
        "launcher": {"title": "Café \"Launcher\"\tΩ", "slug": "example-launcher"},
        "program": "Launcher/Launcher.exe",
        "args": [],
        "skip_args": ["--skip-launcher"],
        "env": {"DXMT_CONFIG": "a\\b\nc\u0001"},
    }
    return [bottle, launch]


def vector_document() -> dict:
    """configuration-id-vectors.json: configuration cases (one with stages) and stages."""
    cases = [{"recipe": case, "seed": seed(case), "id": configuration_id(case), "long_id": configuration_id(case, LONG)}
             for case in vector_cases()]
    stage_cases = stage_vector_cases()
    stages = {f"{s['launcher']['slug']}/{stage_id(s)}": s for s in stage_cases}
    refs = list(stages)
    staged = {"game": {"slug": "baldurs-gate-3"}, "target": {"min_memory_gb": 16},
              "stages": [{"uses": refs[0], "with": {"id": "1086940"}}, {"uses": refs[1], "with": {"skip": True}}]}
    cases.append({"recipe": staged, "stages": stages, "seed": seed(staged, stages), "id": configuration_id(staged, stages=stages),
                  "long_id": configuration_id(staged, LONG, stages)})
    stage_out = [{"stage": stage, "canonical": canonical({k: v for k, v in stage.items() if k not in STAGE_DESCRIPTIVE}),
                  "id": stage_id(stage), "long_id": stage_id(stage, LONG)} for stage in stage_cases]
    return {"seed_version": SEED_VERSION, "cases": cases, "stages": stage_out}


def write_vectors() -> None:
    document = vector_document()
    VECTORS.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {VECTORS.name}: {len(document['cases'])} configuration cases, {len(document['stages'])} stages")


def main(argv: list[str]) -> int:
    if argv[1:] == ["--vectors"]:
        write_vectors()
        return 0
    from common import ROOT, load_yaml
    if len(argv) == 3 and argv[1] == "--stage":
        print(stage_id(load_yaml(Path(argv[2]))))
        return 0
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    recipe = load_yaml(Path(argv[1]))
    stages = {use["uses"]: load_yaml(ROOT / "stages" / f"{use['uses']}.yaml") for use in recipe.get("stages") or []}
    print(configuration_id(recipe, stages=stages))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

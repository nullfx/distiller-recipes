#!/usr/bin/env python3
"""Tests for the schemas and scripts. Run: python scripts/test_scripts.py"""
from __future__ import annotations

import copy
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_index  # noqa: E402
import check_pr  # noqa: E402
import components as components_rules  # noqa: E402
import configuration_id as config  # noqa: E402
import issue_to_report  # noqa: E402
import scoring  # noqa: E402
import update_components  # noqa: E402
from common import ROOT, hardware_key, load_yaml, validator  # noqa: E402

D3DMETAL = "example-dx11-game-84d4d597"
WINED3D = "example-legacy-dx9-game-6c74ceaa"
BASE = load_yaml(ROOT / f"recipes/example-dx11-game/{D3DMETAL}.yaml")


def recipe_errors(data) -> list:
    return list(validator("recipe.schema.json").iter_errors(data))


def with_change(change):
    data = copy.deepcopy(BASE)
    change(data)
    return data


class RecipeSchemaTests(unittest.TestCase):
    def test_sample_is_valid(self):
        self.assertEqual(recipe_errors(BASE), [])

    def test_schema_6_is_for_a_wrapper_or_vulkan_driver(self):
        def stack(**extra):
            return lambda d: d["stack"].update(extra)
        six = lambda change: with_change(lambda d: (change(d), d.update({"schema": 6})))
        self.assertEqual(recipe_errors(six(stack(wrapper="dgvoodoo2", wrapper_version="2.87.6"))), [])
        self.assertEqual(recipe_errors(six(stack(vulkan_driver="moltenvk"))), [])
        self.assertTrue(recipe_errors(with_change(stack(wrapper="dgvoodoo2"))), "a wrapper needs schema 6")
        self.assertTrue(recipe_errors(six(lambda d: None)), "schema 6 is only for recipes that use one")
        self.assertTrue(recipe_errors(six(stack(wrapper_version="2.87.6"))), "a version needs its wrapper")
        self.assertTrue(recipe_errors(six(stack(wrapper="../dgvoodoo2"))))

    def test_rejects_host_code_injection_through_env(self):
        for key in ["DYLD_INSERT_LIBRARIES", "PATH", "WINEDLLPATH", "WINEPREFIX", "WINELOADER", "WINEDLLOVERRIDES"]:
            with self.subTest(key=key):
                self.assertTrue(recipe_errors(with_change(lambda d: d["env"].update({key: "x"}))))

    def test_allows_tuning_env(self):
        for key in ["WINEMSYNC", "DXMT_CONFIG", "MTL_HUD_ENABLED", "D3DM_SUPPORT_DXR", "DXVK_HUD"]:
            with self.subTest(key=key):
                self.assertEqual(recipe_errors(with_change(lambda d: d["env"].update({key: "1"}))), [])

    def test_rejects_paths_outside_the_bottle(self):
        for path in ["/etc/hosts", "../escape.exe", "cache/../../x", "D:\\game.exe", "~/x", "drive_c/../x", "Z:/x"]:
            with self.subTest(path=path):
                self.assertTrue(recipe_errors(with_change(lambda d: d["launch"].update({"exe": path}))))

    def test_accepts_bottle_paths(self):
        for path in ["C:\\Games\\a.exe", "c:/Games/a.exe", "drive_c/Games/a.exe", "cache/setup.exe"]:
            with self.subTest(path=path):
                self.assertEqual(recipe_errors(with_change(lambda d: d["launch"].update({"exe": path}))), [])

    def test_downloads_need_https_and_checksum(self):
        http = {"download": {"url": "http://example.com/a.zip", "sha256": "0" * 64, "to": "cache/a.zip"}}
        no_sum = {"download": {"url": "https://example.com/a.zip", "to": "cache/a.zip"}}
        for step in [http, no_sum]:
            with self.subTest(step=step):
                self.assertTrue(recipe_errors(with_change(lambda d: d["install"].append(step))))

    def test_schema_4_has_every_kind_of_download(self):
        url = "https://downloads.example.com/getInstaller?os=win"
        page = "https://www.example.com/download"
        steps = [
            {"download": {"url": url, "signer": "Example Publisher, Inc.", "to": "cache/Setup.exe"}},
            {"download": {"url": url, "sha256": "0" * 64, "signer": "Example Publisher, Inc.", "to": "cache/Setup.exe"}},
            {"user_download": {"id": "installer", "prompt": "Download it.", "page": page, "sha256": "0" * 64, "to": "cache/Setup.exe"}},
        ]

        def recipe(step, installer=None):
            def change(d):
                d["game"]["installer"] = installer if installer is not None else {"url": url, "updates": True}
                d["install"] = [step]
            return with_change(change)

        for step in steps:
            with self.subTest(step=step):
                self.assertEqual(recipe_errors(recipe(step)), [])
        neither = {"download": {"url": url, "to": "cache/Setup.exe"}}
        self.assertTrue(recipe_errors(recipe(neither)), "A download needs a checksum or a signer")
        for bad in [{"signer": " Padded"}, {"signer": ""}, {"page": "http://www.example.com/download"}, {"to": "../Setup.exe"}]:
            with self.subTest(bad=bad):
                key = "user_download" if "page" in bad else "download"
                step = {key: {**(steps[2] if key == "user_download" else steps[0])[key], **bad}}
                self.assertTrue(recipe_errors(recipe(step)))
        self.assertTrue(recipe_errors(recipe(steps[0], installer={})), "An installer needs a url or a page")
        self.assertEqual(recipe_errors(recipe(steps[2], installer={"page": page})), [], "or only a page")

    def test_only_schema_4_with_a_configuration_id(self):
        for schema in [1, 2, 3, 5]:
            with self.subTest(schema=schema):
                self.assertTrue(recipe_errors(with_change(lambda d: d.update({"schema": schema}))))
        for good in [D3DMETAL, D3DMETAL + "-2", "example-dx11-game-84d4d597abcd", "a1-0123abcd-17"]:
            with self.subTest(id=good):
                self.assertEqual(recipe_errors(with_change(lambda d: d.update({"id": good}))), [])
        for bad in ["d3dmetal", "example-dx11-game-84D4D597", "example-dx11-game-84d4d5", "example-dx11-game-84d4d597-0", "example-dx11-game-84d4d597-01"]:
            with self.subTest(id=bad):
                self.assertTrue(recipe_errors(with_change(lambda d: d.update({"id": bad}))))

    def test_targets_and_graphics_versions(self):
        for target in [{"max_memory_gb": 8}, {"min_memory_gb": 64, "chip_tier": ["Max", "Ultra"]}, {"chip_tier": "Pro", "min_gpu_cores": 16}]:
            with self.subTest(target=target):
                self.assertEqual(recipe_errors(with_change(lambda d: d.update({"target": target}))), [])
        for target in [{}, {"memory_gb": 8}, {"chip_tier": "Mega"}, {"max_memory_gb": "8"}]:
            with self.subTest(target=target):
                self.assertTrue(recipe_errors(with_change(lambda d: d.update({"target": target}))))
        self.assertEqual(recipe_errors(with_change(lambda d: d["stack"].update({"graphics_version": "4.0b3"}))), [])
        self.assertTrue(recipe_errors(with_change(lambda d: d["stack"].update({"graphics_version": "latest"}))))

    def test_rejects_shell_steps_and_unknown_verbs(self):
        self.assertTrue(recipe_errors(with_change(lambda d: d["install"].append({"shell": "rm -rf ~"}))))
        self.assertTrue(recipe_errors(with_change(lambda d: d["prefix"].update({"winetricks": ["sandbox"]}))))

    def test_step_must_have_one_key(self):
        two = {"copy": {"from": "cache/a", "to": "cache/b"}, "winetricks": ["xact"]}
        self.assertTrue(recipe_errors(with_change(lambda d: d["install"].append(two))))


class UserFolderTests(unittest.TestCase):
    def step(self, to):
        return {"user_folder": {"id": "game-folder", "prompt": "Choose the game folder", "to": to}}

    def test_accepts_folders_on_drive_c(self):
        for to in ["C:\\Games\\Example", "c:/Games/Example", "drive_c/Games/Example"]:
            with self.subTest(to=to):
                self.assertEqual(recipe_errors(with_change(lambda d: d["install"].append(self.step(to)))), [])

    def test_rejects_other_places(self):
        for to in ["C:\\", "C:\\windows\\system32", "drive_c/Windows", "cache/game", "D:\\Games", "C:\\Games\\..\\windows"]:
            with self.subTest(to=to):
                self.assertTrue(recipe_errors(with_change(lambda d: d["install"].append(self.step(to)))))


class ContributionScopeTests(unittest.TestCase):
    def test_allows_recipes_and_reports(self):
        errors, notices = check_pr.problems([
            ("A", "recipes/my-game/my-game-0123abcd.yaml"),
            ("A", "recipes/my-game/my-game-0123abcd-2.yaml"),
            ("A", "reports/my-game/my-game-0123abcd/octocat-20261106.yaml"),
            ("A", "media/my-game/my-game-0123abcd/1.jpg"),
        ])
        self.assertEqual(errors, [])
        self.assertEqual(len(notices), 1, "Only the screenshot gets a reminder to look at it")

    def test_flags_edits_to_existing_recipes(self):
        errors, notices = check_pr.problems([("M", "recipes/my-game/my-game-0123abcd.yaml")])
        self.assertEqual(errors, [])
        self.assertEqual(len(notices), 1)

    def test_allows_stages_and_flags_bottle_stages(self):
        kinds = {"stages/steam/steam-0123abcd.yaml": "bottle", "stages/larian/larian-0123abcd.yaml": "launch"}
        errors, notices = check_pr.problems([("A", path) for path in kinds], kind_of=kinds.get)
        self.assertEqual(errors, [])
        self.assertEqual(len(notices), 1)
        self.assertIn("bottle stage", notices[0])
        for bad in ["stages/steam/steam.yaml", "stages/steam/steam-0123abcd.yml", "stages/steam-0123abcd.yaml"]:
            with self.subTest(bad=bad):
                errors, _ = check_pr.problems([("A", bad)], kind_of=lambda _: None)
                self.assertTrue(errors)
        errors, _ = check_pr.problems([("D", "stages/steam/steam-0123abcd.yaml")], kind_of=kinds.get)
        self.assertTrue(errors, "Forks can't delete stages")

    def test_rejects_everything_else(self):
        for change in [
            ("M", ".github/workflows/validate.yml"),
            ("M", "schema/recipe.schema.json"),
            ("A", "recipes/my-game/run.sh"),
            ("A", "recipes/../scripts/x.yaml"),
            ("D", "recipes/my-game/my-game-0123abcd.yaml"),
            ("A", "recipes/my-game/d3dmetal.yaml"),
        ]:
            with self.subTest(change=change):
                errors, _ = check_pr.problems([change])
                self.assertTrue(errors)


class SourceTests(unittest.TestCase):
    """components/<kind>/<tag>.yaml: where the Wine builds, graphics layers and winetricks recipes need come from."""

    NEW = {
        "schema": 2, "tag": "my-wine", "kind": "wine", "name": "My Wine", "publisher": "Someone",
        "homepage": "https://github.com/someone/engines", "license": "LGPL-2.1-or-later",
        "watch": {"github_release": {"repository": "someone/engines", "asset": r"^MyWine([0-9][0-9._]*)\.tar\.xz$"}},
        "provides": {"family": "mywine", "arch": "x86_64"},
        "libraries_from": "wine-staging",
        "versions": [
            {"version": "10.0_8", "url": "https://github.com/someone/engines/releases/download/v1.0/MyWine10.0_8.tar.xz", "sha256": "a" * 64},
            {"version": "11.0_1", "url": "https://github.com/someone/engines/releases/download/v1.0/MyWine11.0_1.tar.xz", "sha256": "b" * 64,
             "problem": "Doesn't start."},
        ],
    }

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "schema").mkdir()
        (self.root / "schema" / "component.schema.json").write_text((ROOT / "schema/component.schema.json").read_text())
        for path in ROOT.glob("components/*/*.yaml"):
            target = self.root / path.relative_to(ROOT)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(path.read_text())

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, relative: str, data) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(data, sort_keys=False))

    def collect(self) -> tuple[dict, list[str]]:
        errors: list[str] = []
        with mock.patch.object(build_index, "ROOT", self.root), mock.patch("common.ROOT", self.root):
            components = build_index.collect_components(errors)
        return components, errors

    def test_repository_sources_are_valid(self):
        components, errors = self.collect()
        self.assertEqual(errors, [])
        self.assertEqual(sorted(components), ["crossover-sikarugir", "dxmt", "dxvk-macos", "moltenvk", "sikarugir",
                                              "wine-devel", "wine-stable", "wine-staging", "winetricks"])
        self.assertEqual(build_index.wine_families(components), {"winehq", "crossover", "sikarugir"})
        for family, source in {"winehq": "wine-staging", "crossover": "crossover-sikarugir", "sikarugir": "sikarugir"}.items():
            self.assertEqual(build_index.family_source(components, family), source)
        for tag, data in components.items():
            self.assertTrue(data["versions"], f"{tag} lists no versions, so Distiller can't download it")
            for entry in data["versions"]:
                self.assertIsInstance(entry["version"], str, f"{tag}: quote versions so YAML keeps them as text")

    def test_a_new_source(self):
        self.write("components/wine/my-wine.yaml", self.NEW)
        components, errors = self.collect()
        self.assertEqual(errors, [])
        self.assertIn("mywine", build_index.wine_families(components))
        self.assertEqual(build_index.family_source(components, "mywine"), "my-wine", "a family's only source is its source")
        index = build_index.components_index(components, "https://github.com/nullfx/distiller-recipes")
        self.assertEqual(index["schema"], 2)
        kinds = [c["kind"] for c in index["components"]]
        order = sorted(set(kinds), key=kinds.index)
        self.assertEqual(order, [kind for kind in components_rules.KINDS if kind in order], "Wine, graphics, winetricks, wrappers, Vulkan drivers")

    def test_rejects_broken_sources(self):
        url = "https://github.com/someone/engines/releases/download/v1.0/MyWine{}.tar.xz"
        cases = {
            "file name isn't the tag": ("components/wine/other.yaml", {}),
            "wrong folder": ("components/graphics/my-wine.yaml", {}),
            "http homepage": ("components/wine/my-wine.yaml", {"homepage": "http://example.com"}),
            "no version group": ("components/wine/my-wine.yaml", {"watch": {"github_release": {"repository": "a/b", "asset": "^engine\\.tar\\.xz$"}}}),
            "not a repository": ("components/wine/my-wine.yaml", {"watch": {"github_release": {"repository": "https://github.com/a/b", "asset": "^e([0-9]+)$"}}}),
            "two watches": ("components/wine/my-wine.yaml", {"watch": {"homebrew": {"cask": "x"}, "github_tag": {"repository": "a/b", "tag": "^([0-9]+)$"}}}),
            "no family": ("components/wine/my-wine.yaml", {"provides": {"arch": "x86_64"}}),
            "libraries from nowhere": ("components/wine/my-wine.yaml", {"libraries_from": "nothing"}),
            "libraries from itself": ("components/wine/my-wine.yaml", {"libraries_from": "my-wine"}),
            "wine with a backend": ("components/wine/my-wine.yaml", {"provides": {"family": "mywine", "backend": "dxvk"}}),
            "unknown field": ("components/wine/my-wine.yaml", {"install_script": "curl | sh"}),
            "no licence": ("components/wine/my-wine.yaml", {"license": ""}),
            "a second recommended winehq": ("components/wine/my-wine.yaml", {"provides": {"family": "winehq"}, "recommended": True}),
            "no checksum": ("components/wine/my-wine.yaml", {"versions": [{"version": "1.0", "url": url.format("1.0")}]}),
            "bad checksum": ("components/wine/my-wine.yaml", {"versions": [{"version": "1.0", "url": url.format("1.0"), "sha256": "abc"}]}),
            "a number for a version": ("components/wine/my-wine.yaml", {"versions": [{"version": 11.2, "url": url.format("11.2"), "sha256": "a" * 64}]}),
            "from elsewhere": ("components/wine/my-wine.yaml", {"versions": [{"version": "1.0", "url": "https://example.com/MyWine1.0.tar.xz", "sha256": "a" * 64}]}),
            "plain http": ("components/wine/my-wine.yaml", {"watch": {"homebrew": {"cask": "my-wine"}},
                                                             "versions": [{"version": "1.0", "url": "http://example.com/w.tar.xz", "sha256": "a" * 64}]}),
            "newest first": ("components/wine/my-wine.yaml", {"versions": list(reversed(NEW_VERSIONS))}),
            "twice": ("components/wine/my-wine.yaml", {"versions": [NEW_VERSIONS[0], NEW_VERSIONS[0]]}),
            "winetricks with a family": ("components/winetricks/my-wine.yaml", {"kind": "winetricks"}),
            "a second winetricks": ("components/winetricks/my-wine.yaml", {"kind": "winetricks", "provides": {}, "libraries_from": None}),
        }
        for name, (path, change) in cases.items():
            with self.subTest(name):
                for folder in ("wine", "graphics", "winetricks"):
                    (self.root / f"components/{folder}/my-wine.yaml").unlink(missing_ok=True)
                (self.root / "components/wine/other.yaml").unlink(missing_ok=True)
                data = {key: value for key, value in {**self.NEW, **change}.items() if value is not None}
                self.write(path, data)
                _, errors = self.collect()
                self.assertTrue(errors, name)

    WRAPPER = {
        "schema": 2, "tag": "my-wrapper", "kind": "wrapper", "name": "My Wrapper", "publisher": "Someone",
        "homepage": "https://github.com/someone/wrapper", "license": "MIT",
        "watch": {"github_release": {"repository": "someone/wrapper", "asset": r"^wrapper\.zip$", "release": r"^v([0-9.]+)$"}},
        "provides": {"accepts": ["d3d9"], "outputs": "d3d11"},
        "apply": {"dlls": [{"from": "x86", "to": "syswow64", "files": ["d3d9.dll"]}],
                  "config": [{"from": "wrapper.ini", "to": "Wrapper/wrapper.ini", "set": {"General.Output": "d3d11"}}]},
        "versions": [{"version": "1.0", "url": "https://github.com/someone/wrapper/releases/download/v1.0/wrapper.zip", "sha256": "a" * 64}],
    }
    VULKAN = {
        "schema": 2, "tag": "my-vulkan", "kind": "vulkan", "name": "My Vulkan", "publisher": "Someone",
        "homepage": "https://github.com/someone/vulkan", "license": "Apache-2.0",
        "watch": {"github_release": {"repository": "someone/vulkan", "asset": r"^vk-([0-9.]+)\.tar$"}},
        "provides": {"arch": "universal"},
        "apply": {"icd": "lib/vk_icd.json"},
        "versions": [{"version": "1.0", "url": "https://github.com/someone/vulkan/releases/download/v1.0/vk-1.0.tar", "sha256": "a" * 64}],
    }

    def test_wrappers_and_vulkan_drivers_say_how_theyre_applied(self):
        self.write("components/wrapper/my-wrapper.yaml", self.WRAPPER)
        self.write("components/vulkan/my-vulkan.yaml", self.VULKAN)
        components, errors = self.collect()
        self.assertEqual(errors, [])
        self.assertEqual(components["my-wrapper"]["provides"]["outputs"], "d3d11")

        wrapper, vulkan = "components/wrapper/my-wrapper.yaml", "components/vulkan/my-vulkan.yaml"
        dlls = self.WRAPPER["apply"]["dlls"][0]
        cases = {
            "a wrapper without apply": (wrapper, self.WRAPPER, {"apply": None}),
            "a wrapper without outputs": (wrapper, self.WRAPPER, {"provides": {"accepts": ["d3d9"]}}),
            "a wrapper with a Vulkan driver file": (wrapper, self.WRAPPER, {"apply": {**self.WRAPPER["apply"], "icd": "x.json"}}),
            "out of the download": (wrapper, self.WRAPPER, {"apply": {"dlls": [{**dlls, "from": "../x86"}]}}),
            "an absolute path": (wrapper, self.WRAPPER, {"apply": {"dlls": [{**dlls, "from": "/usr/lib"}]}}),
            "not a DLL": (wrapper, self.WRAPPER, {"apply": {"dlls": [{**dlls, "files": ["run.exe"]}]}}),
            "into the Windows folder": (wrapper, self.WRAPPER, {"apply": {"dlls": [{**dlls, "to": "windows"}]}}),
            "config out of AppData": (wrapper, self.WRAPPER, {"apply": {"dlls": [dlls], "config": [{"from": "w.ini", "to": "../w.ini"}]}}),
            "a setting over two lines": (wrapper, self.WRAPPER, {"apply": {"dlls": [dlls], "config": [{"from": "w.ini", "to": "w.ini", "set": {"A.b": "1\n[X]"}}]}}),
            "no version group in the tag pattern": (wrapper, self.WRAPPER, {"watch": {"github_release": {"repository": "someone/wrapper", "asset": "^w\\.zip$", "release": "^v.+$"}}}),
            "a Vulkan driver without its file": (vulkan, self.VULKAN, {"apply": None}),
            "a Vulkan driver with DLLs": (vulkan, self.VULKAN, {"apply": {"icd": "x.json", "dlls": [dlls]}}),
            "a Vulkan driver with a backend": (vulkan, self.VULKAN, {"provides": {"backend": "dxvk"}}),
            "a Wine build with apply": ("components/wine/my-wine.yaml", self.NEW, {"apply": {"icd": "x.json"}}),
        }
        for name, (path, base, change) in cases.items():
            with self.subTest(name):
                for old in (wrapper, vulkan, "components/wine/my-wine.yaml"):
                    (self.root / old).unlink(missing_ok=True)
                self.write(path, {key: value for key, value in {**base, **change}.items() if value is not None})
                _, errors = self.collect()
                self.assertTrue(errors, name)

    def test_a_recipes_wrapper_and_vulkan_driver_must_fit(self):
        self.write("components/wrapper/my-wrapper.yaml", self.WRAPPER)
        components, _ = self.collect()

        def check(graphics="dxmt", **stack) -> list[str]:
            recipe = copy.deepcopy(BASE)
            recipe["stack"].update({"runner": {"family": "crossover"}, "graphics": graphics, **stack})
            errors: list[str] = []
            build_index.check_recipe_sources({("my-game", "x"): (ROOT / "recipes/my-game/x.yaml", recipe)}, components, errors)
            return errors

        for graphics in ("wined3d", "dxvk", "dxmt", "d3dmetal"):
            self.assertEqual(check(graphics, wrapper="my-wrapper"), [], f"{graphics} provides Direct3D 11")
        self.assertEqual(check(wrapper="my-wrapper", wrapper_version="1.0", vulkan_driver="moltenvk", vulkan_driver_version="1.4.2"), [])
        self.assertTrue(check(wrapper="moltenvk"), "a Vulkan driver isn't a wrapper")
        self.assertTrue(check(vulkan_driver="my-wrapper"))
        self.assertTrue(check(wrapper="nothing"))
        self.assertTrue(check(wrapper="my-wrapper", wrapper_version="0.1"), "a version nobody lists")
        twelve = copy.deepcopy(components)
        twelve["my-wrapper"]["provides"]["outputs"] = "d3d12"
        errors: list[str] = []
        recipe = copy.deepcopy(BASE)
        recipe["stack"].update({"runner": {"family": "crossover"}, "graphics": "dxmt", "wrapper": "my-wrapper"})
        build_index.check_recipe_sources({("my-game", "x"): (ROOT / "recipes/my-game/x.yaml", recipe)}, twelve, errors)
        self.assertIn("doesn't provide", errors[0], "only D3DMetal provides Direct3D 12")

    def test_real_recipes_need_a_source_for_their_family(self):
        components, _ = self.collect()
        recipe = copy.deepcopy(BASE)
        recipe["stack"]["runner"]["family"] = "gptk"

        def check(slug="my-game", **runner) -> list[str]:
            recipe["stack"]["runner"] = {"family": recipe["stack"]["runner"]["family"], **runner}
            errors: list[str] = []
            build_index.check_recipe_sources({(slug, "x"): (ROOT / f"recipes/{slug}/x.yaml", recipe)}, components, errors)
            return errors

        errors = check()
        self.assertEqual(len(errors), 1)
        self.assertIn("gptk", errors[0])
        self.assertIn("local recipes", errors[0])
        self.assertEqual(check(slug="example-dx11-game"), [], "examples are exempt")
        for family in ("any", "winehq", "crossover", "sikarugir"):
            recipe["stack"]["runner"]["family"] = family
            self.assertEqual(check(), [], family)
        recipe["stack"]["runner"]["family"] = "sikarugir"
        self.assertEqual(check(version="10.0_8"), [], "a version the recommended source lists")
        self.assertEqual(check(source="sikarugir", version="11.0_1"), [], "pinning a version with a problem is the recipe's choice")
        self.assertTrue(check(version="9.9"), "a version nobody lists")
        self.assertTrue(check(source="wine-staging"), "a source of another family")
        self.assertTrue(check(source="nothing"))
        recipe["stack"]["runner"]["family"] = "any"
        self.assertTrue(check(source="wine-staging"), "any can't pin")

    def test_forks_may_add_sources_but_not_change_them(self):
        for path in ("components/wine/my-wine.yaml", "components/winetricks/winetricks.yaml",
                     "components/wrapper/my-wrapper.yaml", "components/vulkan/my-vulkan.yaml"):
            errors, notices = check_pr.problems([("A", path)])
            self.assertEqual(errors, [])
            self.assertEqual(len(notices), 1)
        for change in [("M", "components/wine/wine-staging.yaml"), ("D", "components/wine/wine-staging.yaml"),
                       ("A", "components/tools/x.yaml"), ("A", "components/wine/Bad_Tag.yaml")]:
            with self.subTest(change=change):
                errors, _ = check_pr.problems([change])
                self.assertTrue(errors)


NEW_VERSIONS = SourceTests.NEW["versions"]


class UpdateComponentsTests(unittest.TestCase):
    """update_components.py: finding new versions and adding them to a source's file."""

    def source(self, watch: dict, versions=()) -> dict:
        return {"tag": "x", "kind": "wine", "name": "X", "watch": watch, "versions": list(versions)}

    def test_orders_versions_like_distiller(self):
        ordered = ["9.22", "10.0", "10.0_1", "10.0_8", "11.0", "11.0_1", "11.2", "11.10", "11.21"]
        self.assertEqual(sorted(reversed(ordered), key=components_rules.version_key), ordered)
        self.assertLess(components_rules.version_key("1.10.3-20230507"), components_rules.version_key("1.10.3-20230507-repack"))
        self.assertLess(components_rules.version_key("1.10.3-20230507-repack"), components_rules.version_key("1.10.3-20250511"))

    def test_github_releases(self):
        releases = [
            {"published_at": "2026-10-31T00:00:00Z", "assets": [
                {"name": "wine-staging-11.21-macos-x64.tar.xz", "browser_download_url": "https://github.com/G/b/releases/download/11.21/wine-staging-11.21-macos-x64.tar.xz",
                 "digest": "sha256:" + "c" * 64, "created_at": "2026-10-31T01:00:00Z"},
                {"name": "wine-devel-11.21-macos-x64.tar.xz", "browser_download_url": "https://github.com/G/b/releases/download/11.21/wine-devel-11.21-macos-x64.tar.xz"}]},
            {"published_at": "2026-10-29T00:00:00Z", "assets": [
                {"name": "wine-staging-11.20-osx64.tar.xz", "browser_download_url": "https://github.com/G/b/releases/download/11.20/wine-staging-11.20-osx64.tar.xz", "digest": None}]},
            {"draft": True, "assets": [{"name": "wine-staging-11.22-osx64.tar.xz", "browser_download_url": "https://github.com/G/b/releases/download/x/y"}]},
        ]
        source = self.source({"github_release": {"repository": "G/b", "asset": r"^wine-staging-([0-9.]+)-(?:osx64|macos-x64)\.tar\.xz$"}})
        offered = update_components.discover(source, fetch=lambda url: releases)
        self.assertEqual([(e["version"], e["sha256"], e["published"]) for e in offered],
                         [("11.21", "c" * 64, "2026-10-31"), ("11.20", None, "2026-10-29")])
        added, problems = update_components.new_versions(source, offered)
        self.assertEqual([e["version"] for e in added], ["11.21"], "a source with no versions gets the newest")
        source["versions"] = [{"version": "11.20"}]
        self.assertEqual([e["version"] for e in update_components.new_versions(source, offered)[0]], ["11.21"])
        source["versions"] = [{"version": "11.21"}]
        self.assertEqual(update_components.new_versions(source, offered)[0], [], "only newer versions are added")
        offered.append({"version": "12.0", "url": "https://example.com/w.tar.xz", "sha256": None, "published": None})
        added, problems = update_components.new_versions(source, offered)
        self.assertEqual(added, [])
        self.assertIn("isn't under https://github.com/G/b/releases/download/", problems[0])

    def test_versions_from_release_tags(self):
        releases = [
            {"tag_name": "v1.4.2", "published_at": "2026-07-24T00:00:00Z", "assets": [
                {"name": "MoltenVK-macos.tar", "browser_download_url": "https://github.com/K/M/releases/download/v1.4.2/MoltenVK-macos.tar", "digest": "sha256:" + "d" * 64},
                {"name": "MoltenVK-ios.tar", "browser_download_url": "https://github.com/K/M/releases/download/v1.4.2/MoltenVK-ios.tar"}]},
            {"tag_name": "v1.4.2-rc1", "assets": [
                {"name": "MoltenVK-macos.tar", "browser_download_url": "https://github.com/K/M/releases/download/v1.4.2-rc1/MoltenVK-macos.tar"}]},
            {"tag_name": "2.87.6", "assets": [
                {"name": "MoltenVK-macos.tar", "browser_download_url": "https://github.com/K/M/releases/download/2.87.6/MoltenVK-macos.tar"}]},
        ]
        source = self.source({"github_release": {"repository": "K/M", "asset": r"^MoltenVK-macos\.tar$", "release": r"^v([0-9]+\.[0-9]+\.[0-9]+)$"}})
        offered = update_components.discover(source, fetch=lambda url: releases)
        self.assertEqual([(e["version"], e["sha256"]) for e in offered], [("1.4.2", "d" * 64)],
                         "only release tags the pattern matches: no release candidates")
        self.assertEqual(components_rules.version_pattern(source), r"^v([0-9]+\.[0-9]+\.[0-9]+)$")

    def test_tags_and_homebrew(self):
        tags = [{"name": "20260125"}, {"name": "20250102"}, {"name": "latest"}]
        source = self.source({"github_tag": {"repository": "Winetricks/winetricks", "tag": "^([0-9]{8})$"}})
        offered = update_components.discover(source, fetch=lambda url: tags)
        self.assertEqual([e["url"] for e in offered], ["https://github.com/Winetricks/winetricks/archive/refs/tags/20260125.tar.gz",
                                                        "https://github.com/Winetricks/winetricks/archive/refs/tags/20250102.tar.gz"])
        self.assertTrue(all(e["sha256"] is None for e in offered), "tag archives are hashed by downloading")
        cask = {"version": "11.0_1", "url": "https://github.com/G/b/releases/download/11.0_1/wine-stable-11.0_1-osx64.tar.xz", "sha256": "d" * 64}
        source = self.source({"homebrew": {"cask": "wine-stable"}})
        seen = []
        offered = update_components.discover(source, fetch=lambda url: seen.append(url) or cask)
        self.assertEqual(seen, ["https://formulae.brew.sh/api/cask/wine-stable.json"])
        self.assertEqual(offered, [{"version": "11.0_1", "url": cask["url"], "sha256": "d" * 64, "published": None}])
        formula = {"versions": {"stable": "20260125"}, "urls": {"stable": {"url": "https://github.com/W/w/archive/refs/tags/20260125.tar.gz", "checksum": "e" * 64}}}
        offered = update_components.discover(self.source({"homebrew": {"formula": "winetricks"}}), fetch=lambda url: formula)
        self.assertEqual(offered[0]["sha256"], "e" * 64)

    def test_appends_versions_to_the_file(self):
        text = "schema: 2\ntag: x\n# a comment that stays\nversions: []\n"
        entries = [{"version": "11.20", "url": "https://github.com/G/b/releases/download/11.20/w.tar.xz", "sha256": "a" * 64, "published": "2026-10-29"}]
        once = update_components.append_versions(text, entries)
        self.assertIn("# a comment that stays", once)
        twice = update_components.append_versions(once, [{**entries[0], "version": "11.21", "published": None}])
        data = yaml.safe_load(twice)
        self.assertEqual([v["version"] for v in data["versions"]], ["11.20", "11.21"])
        self.assertIsInstance(data["versions"][0]["version"], str, "11.20 stays text, not the number 11.2")
        self.assertEqual(data["versions"][0]["published"], "2026-10-29")
        self.assertNotIn("published", data["versions"][1])


class ConfigurationIDTests(unittest.TestCase):
    def test_vectors_match_the_code(self):
        """configuration-id-vectors.json, which the app's tests read, must be current."""
        vectors = json.loads(config.VECTORS.read_text())
        self.assertEqual(vectors, json.loads(json.dumps(config.vector_document())), "Run python scripts/configuration_id.py --vectors")
        self.assertTrue(any("stages" in case for case in vectors["cases"]))
        for case in vectors["cases"]:
            self.assertEqual(case["seed"], config.seed(case["recipe"], case.get("stages")))
            self.assertEqual(case["id"], config.configuration_id(case["recipe"], stages=case.get("stages")))

    def test_canonical_form(self):
        self.assertEqual(config.canonical({"b": [1, True, None], "a": "x\"\\\n\u0001é/"}),
                         '{"a":"x\\"\\\\\\n\\u0001é/","b":[1,true,null]}')
        self.assertEqual(config.canonical({"é": 1, "z": 2, "B": 3}), '{"B":3,"z":2,"é":1}', "Keys sorted by code point")
        with self.assertRaises(TypeError):
            config.canonical({"a": 1.5})

    def test_stage_ids_ignore_descriptions_only(self):
        stage = config.stage_vector_cases()[0]
        described = {**stage, "name": "Other", "notes": "n", "authors": ["a"], "id": "steam-00000000"}
        self.assertEqual(config.stage_id(described), config.stage_id(stage))
        changed = copy.deepcopy(stage)
        changed["prefix"]["windows"] = "win11"
        self.assertNotEqual(config.stage_id(changed), config.stage_id(stage))
        self.assertTrue(config.stage_id(stage).startswith("steam-"))

    def test_staged_configurations(self):
        """A staged recipe's configuration comes from its bottle stage, plus the stages it uses;
        recipes without stages keep their IDs."""
        bottle, launch = config.stage_vector_cases()
        stages = {f"steam/{config.stage_id(bottle)}": bottle, f"example-launcher/{config.stage_id(launch)}": launch}
        refs = list(stages)
        recipe = {"game": {"slug": "g1"}, "stages": [{"uses": refs[0], "with": {"id": "1"}}]}
        base = config.configuration_id(recipe, stages=stages)
        self.assertIn("wine=sikarugir", config.seed(recipe, stages))
        self.assertEqual(config.configuration_id({**recipe, "stages": [{"uses": refs[0], "with": {"id": "2"}}]}, stages=stages), base,
                         "The game's launcher ID and skip are settings, not the configuration")
        self.assertNotEqual(config.configuration_id({**recipe, "stages": recipe["stages"] + [{"uses": refs[1]}]}, stages=stages), base)
        other = copy.deepcopy(bottle)
        other["stack"]["graphics"] = "dxvk"
        other_ref = f"steam/{config.stage_id(other)}"
        self.assertNotEqual(config.configuration_id({**recipe, "stages": [{"uses": other_ref, "with": {"id": "1"}}]}, stages={**stages, other_ref: other}), base,
                            "The same game under another Steam setup is another configuration")
        with self.assertRaises(KeyError):
            config.seed(recipe)

    def test_same_configuration_same_id(self):
        a = {"game": {"slug": "g1"}, "stack": {"runner": {"family": "winehq", "min_version": "10.0"}, "graphics": "dxvk"},
             "prefix": {"winetricks": ["vcrun2022", "corefonts"]}, "launch": {"exe": "C:\\a.exe"}, "env": {"DXVK_HUD": "1"}}
        b = {"game": {"slug": "g1"}, "stack": {"runner": {"family": "winehq", "min_version": "11.0"}, "graphics": "dxvk"},
             "install": [{"winetricks": ["CoreFonts"]}, {"winetricks": ["vcrun2022", "corefonts"]}], "launch": {"exe": "C:\\b.exe"}}
        self.assertEqual(config.configuration_id(a), config.configuration_id(b),
                         "Order, case, repeats, min_version, launch and env don't change the configuration")
        for change in [
            lambda r: r["stack"]["runner"].update({"source": "wine-devel"}),
            lambda r: r["stack"]["runner"].update({"version": "11.21"}),
            lambda r: r["stack"].update({"graphics": "dxmt"}),
            lambda r: r["stack"].update({"graphics_version": "1.10.3"}),
            lambda r: r["prefix"]["winetricks"].append("xact"),
            lambda r: r.update({"target": {"max_memory_gb": 8}}),
            lambda r: r["game"].update({"slug": "g2"}),
        ]:
            changed = copy.deepcopy(a)
            change(changed)
            with self.subTest(changed=changed):
                self.assertNotEqual(config.configuration_id(changed), config.configuration_id(a))

    def test_ids_parse(self):
        self.assertEqual(config.parse("portal-2-0123abcd", "portal-2"), ("0123abcd", 1))
        self.assertEqual(config.parse("portal-2-0123abcd-12", "portal-2"), ("0123abcd", 12))
        self.assertEqual(config.parse("portal-2-0123abcd4567", "portal-2"), ("0123abcd4567", 1))
        self.assertEqual(config.base("portal-2-0123abcd-2", "portal-2"), "portal-2-0123abcd")
        for bad in ["portal-2-0123abc", "portal-0123abcd", "portal-2-0123abcd-1", "portal-2-0123abcd-x", "portal-2-0123abcd0"]:
            with self.subTest(bad=bad):
                self.assertIsNone(config.parse(bad, "portal-2"))

    def test_ranked_needs_reports(self):
        self.assertEqual(scoring.ranked([100.0]), 62.5, "One perfect report is pulled well toward 50")
        self.assertGreater(scoring.ranked([80.0] * 300), scoring.ranked([100.0]), "Hundreds of good reports outrank one perfect one")
        self.assertIsNone(scoring.ranked([]))


class IndexTests(unittest.TestCase):
    def test_hardware_key_matches_app_format(self):
        hardware = {"chip_family": "M3", "chip_tier": "Pro", "gpu_cores": 18, "memory_gb": 18, "macos": "27.1"}
        self.assertEqual(hardware_key(hardware), "M3-Pro-18gpu-18gb-macos27")
        del hardware["gpu_cores"]
        self.assertEqual(hardware_key(hardware), "M3-Pro-xgpu-18gb-macos27")

    def test_scores_reports_and_averages_them(self):
        measured = {"stars": 5, "crashed": False, "measured": {"fps_avg": 60, "fps_1pct_low": 45, "histogram": [0, 0, 100, 0, 0, 0, 0, 0]}}
        self.assertEqual(scoring.report_score(measured), 100.0, "60 fps, 45 low, every frame at 60: full marks")
        slow = {"stars": 3, "crashed": True, "measured": {"fps_avg": 30, "fps_1pct_low": 15, "histogram": [0, 0, 0, 0, 0, 50, 30, 20]}}
        # 40×30/60 + 20×15/45 = 26.7; smoothness 20×50% = 10; crashed 0; 3 stars 6.
        self.assertEqual(scoring.report_score(slow), 42.7)
        unmeasured = {"stars": 4, "crashed": False}
        self.assertEqual(scoring.report_score(unmeasured), 90.0, "(10 + 8) of 20, scaled to 100")
        summary = build_index.summarize([measured, slow, unmeasured])
        self.assertEqual(summary["rating"], round((100 + 42.7 + 90) / 3, 1), "Shown from the first report, averaged")
        self.assertEqual(summary["stars"], 4.0)
        self.assertEqual(summary["measured_reports"], 2)
        self.assertEqual(summary["median_fps"], 45.0)
        self.assertEqual(build_index.summarize([])["rating"], None)
        self.assertNotIn("tier", summary, "No medals")

    def test_zero_stars_score_no_rating_points(self):
        # 0 stars is a real answer (unplayable): the rating part is 0 of 10, not 2.
        unplayable = {"stars": 0, "crashed": True}
        self.assertEqual(scoring.report_score(unplayable), 0.0)
        smooth_but_hated = {"stars": 0, "crashed": False, "measured": {"fps_avg": 60, "fps_1pct_low": 45, "histogram": [0, 0, 100, 0, 0, 0, 0, 0]}}
        self.assertEqual(scoring.report_score(smooth_but_hated), 90.0)
        self.assertEqual(build_index.summarize([unplayable, {"stars": 5, "crashed": False}])["stars"], 2.5)

    def test_repository_is_valid(self):
        errors: list[str] = []
        build_index.collect(errors)
        self.assertEqual(errors, [])


class GameFileTests(unittest.TestCase):
    """games/<slug>.yaml: the catalogue entry every recipe needs."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for folder in ["schema", "games", "recipes/real-game", "reports"]:
            (self.root / folder).mkdir(parents=True, exist_ok=True)
        for name in ["recipe.schema.json", "report.schema.json", "game.schema.json", "stage.schema.json"]:
            (self.root / "schema" / name).write_text((ROOT / "schema" / name).read_text())
        self.recipe = yaml.safe_load((ROOT / f"recipes/example-legacy-dx9-game/{WINED3D}.yaml").read_text())
        self.recipe["game"] = {"title": "Real Game", "slug": "real-game", "installer": {"url": "https://cdn.example.com/RealGameSetup.exe"}}
        self.recipe["id"] = config.configuration_id(self.recipe)
        self.recipe.pop("forked_from", None)
        self.game = {"schema": 1, "slug": "real-game", "title": "Real Game", "genres": ["rpg"],
                     "description": "  A game.\n", "installer": {"url": "https://cdn.example.com/RealGameSetup.exe"}}

    def tearDown(self):
        self.tmp.cleanup()

    def write(self):
        (self.root / f"recipes/real-game/{self.recipe['id']}.yaml").write_text(yaml.safe_dump(self.recipe))
        if self.game is not None:
            (self.root / "games/real-game.yaml").write_text(yaml.safe_dump(self.game))

    def collect(self):
        self.write()
        errors: list[str] = []
        with mock.patch.object(build_index, "ROOT", self.root), mock.patch("common.ROOT", self.root):
            result = build_index.collect(errors)
        return errors, result

    def test_valid_game_builds_catalogue_and_detail(self):
        errors, (games, recipes, reports) = self.collect()
        self.assertEqual(errors, [])
        with mock.patch.object(build_index, "ROOT", self.root):
            index, details = build_index.build_index(games, recipes, reports, "https://github.com/nullfx/distiller-recipes")
        self.assertEqual(index["schema"], 4)
        entry = index["games"][0]
        self.assertEqual(entry["description"], "A game.")
        self.assertEqual(entry["genres"], ["rpg"])
        self.assertEqual(entry["detail"], "games/real-game.json")
        self.assertEqual(entry["graphics"], ["wined3d"])
        self.assertEqual(entry["summary"]["reports"], 0)
        self.assertIn("recipes", entry, "The app still reads recipes from index.json")
        detail = details["real-game"]
        self.assertEqual(detail["recipes"][0]["recipe"]["id"], self.recipe["id"])
        self.assertEqual(detail["recipes"][0]["reports"], [])

    def write_variant(self, recipe):
        (self.root / f"recipes/real-game/{recipe['id']}.yaml").write_text(yaml.safe_dump(recipe))

    def test_ids_must_be_the_configurations(self):
        self.recipe["id"] = "wined3d"
        errors, _ = self.collect()
        self.assertTrue(any("its ID is" in e and config.configuration_id(self.recipe) in e for e in errors), errors)
        self.recipe["id"] = "real-game-00000000"
        errors, _ = self.collect()
        self.assertTrue(any("doesn't match the configuration it describes" in e for e in errors), errors)

    def test_variants_sit_beside_their_configuration(self):
        base = self.recipe["id"]
        variant = copy.deepcopy(self.recipe)
        variant["id"] = f"{base}-2"
        variant["launch"]["args"] = ["-fullscreen"]
        self.write_variant(variant)
        errors, (_, recipes, _) = self.collect()
        self.assertEqual(errors, [])
        self.assertEqual(sorted(rid for _, rid in recipes), [base, f"{base}-2"])
        with mock.patch.object(build_index, "ROOT", self.root):
            index, _ = build_index.build_index(*self.collect()[1], "https://github.com/x/y")
        entries = index["games"][0]["recipes"]
        self.assertEqual([(e["configuration"], e["variant"]) for e in entries], [(base, 1), (base, 2)])
        self.assertTrue(all(len(e["revision"]) == 12 for e in entries))

    def test_a_variant_needs_its_configuration_and_different_settings(self):
        base = self.recipe["id"]
        same = copy.deepcopy(self.recipe)
        same["id"] = f"{base}-2"
        same["name"] = "Only the name differs"
        self.write_variant(same)
        errors, _ = self.collect()
        self.assertTrue(any("has the same settings as" in e for e in errors), errors)
        (self.root / f"recipes/real-game/{base}-2.yaml").unlink()
        orphan = copy.deepcopy(self.recipe)
        orphan["id"] = f"{base}-3"
        orphan["launch"]["args"] = ["-x"]
        self.write_variant(orphan)
        (self.root / f"recipes/real-game/{base}.yaml").unlink()
        self.recipe["id"] = f"{base}-3"
        self.recipe["launch"]["args"] = ["-x"]
        errors, _ = self.collect()
        self.assertTrue(any("variant 3 of" in e and "isn't here" in e for e in errors), errors)

    def test_twelve_characters_only_after_a_collision(self):
        long_id = config.configuration_id(self.recipe, config.LONG)
        self.recipe["id"] = long_id
        errors, _ = self.collect()
        self.assertTrue(any("use the 8-character ID" in e for e in errors), errors)
        # Another configuration whose hash starts with the same 8 characters: then 12 is right.
        other = copy.deepcopy(self.recipe)
        other["stack"]["graphics"] = "dxvk"
        real = config.digest
        fake = {config.seed(self.recipe): real(self.recipe), config.seed(other): real(self.recipe)[:8] + "f" * 56}
        with mock.patch.object(config, "digest", lambda r, stages=None: fake.get(config.seed(r, stages)) or real(r, stages)):
            other["id"] = config.configuration_id(other, config.LONG)
            self.write_variant(other)
            errors, _ = self.collect()
        self.assertEqual(errors, [])

    def test_reports_from_an_older_revision(self):
        report_dir = self.root / f"reports/real-game/{self.recipe['id']}"
        report_dir.mkdir(parents=True)
        report = {"schema": 3, "game": "real-game", "recipe": self.recipe["id"], "stars": 4, "crashed": False,
                  "hardware": {"chip": "Apple M2", "chip_family": "M2", "chip_tier": "Base", "memory_gb": 16, "macos": "27.1", "rosetta": True},
                  "date": "2026-12-01"}
        (report_dir / "newer.yaml").write_text(yaml.safe_dump(report))
        (report_dir / "older.yaml").write_text(yaml.safe_dump({**report, "revision": "000000000000", "date": "2026-11-01"}))
        errors, triple = self.collect()
        self.assertEqual(errors, [])
        with mock.patch.object(build_index, "ROOT", self.root):
            index, details = build_index.build_index(*triple, "https://github.com/x/y")
        self.assertEqual([r["current"] for r in details["real-game"]["recipes"][0]["reports"]], [True, False])
        self.assertEqual(index["games"][0]["recipes"][0]["summary"]["reports"], 2, "Older revisions still count")

    def test_installer_may_name_its_download_page(self):
        page = "https://www.example.com/download"
        self.recipe["game"]["installer"]["page"] = page
        self.game["installer"]["page"] = page
        errors, (games, recipes, reports) = self.collect()
        self.assertEqual(errors, [])
        with mock.patch.object(build_index, "ROOT", self.root):
            index, _ = build_index.build_index(games, recipes, reports, "https://github.com/nullfx/distiller-recipes")
        self.assertEqual(index["games"][0]["installer"]["page"], page, "The page reaches the catalogue")

        self.game["installer"]["page"] = "http://www.example.com/download"
        errors, _ = self.collect()
        self.assertTrue(errors, "Only https pages")

    def test_installer_with_only_a_page_stays_out_of_older_apps_way(self):
        page = "https://www.example.com/download"
        self.recipe["game"]["installer"] = {"page": page}
        self.recipe["install"] = [{"user_download": {"id": "installer", "prompt": "Download it.", "page": page, "sha256": "0" * 64, "to": "cache/Setup.exe"}},
                                  {"run_windows": {"path": "cache/Setup.exe"}}]
        self.game["installer"] = {"page": page, "updates": True}
        errors, (games, recipes, reports) = self.collect()
        self.assertEqual(errors, [])
        with mock.patch.object(build_index, "ROOT", self.root):
            index, details = build_index.build_index(games, recipes, reports, "https://github.com/nullfx/distiller-recipes")
        entry = index["games"][0]
        self.assertNotIn("installer", entry, "Distiller 1.0 can't read an installer without a url")
        self.assertEqual(entry["download_page"], page)
        self.assertTrue(entry["download_page_updates"])
        self.assertNotIn("installer", details["real-game"])

    def test_user_downloads_only_from_the_games_download_page(self):
        page = "https://www.example.com/download"
        self.recipe["game"]["installer"] = {"page": "https://mirror.example.com/files"}
        self.recipe["install"] = [{"user_download": {"id": "installer", "prompt": "Download it.", "page": "https://mirror.example.com/files", "sha256": "0" * 64, "to": "cache/Setup.exe"}}]
        self.game["installer"] = {"page": page}
        errors, _ = self.collect()
        self.assertTrue(any("isn't the official download page" in e for e in errors), errors)
        self.assertTrue(any("user_download from https://mirror.example.com/files" in e for e in errors), errors)

    def test_every_recipe_needs_a_game_file(self):
        self.game = None
        errors, _ = self.collect()
        self.assertTrue(any("there's no games/real-game.yaml" in e for e in errors), errors)

    def test_recipe_must_agree_with_game(self):
        self.recipe["game"]["title"] = "Other Title"
        self.recipe["game"]["installer"] = {"url": "https://mirror.example.com/RealGameSetup.exe"}
        errors, _ = self.collect()
        self.assertTrue(any("differs from games/real-game.yaml" in e for e in errors), errors)
        self.assertTrue(any("isn't the official installer" in e for e in errors), errors)

    def test_game_without_recipes_and_bad_fields_are_rejected(self):
        (self.root / "games/lonely-game.yaml").write_text(yaml.safe_dump({"schema": 1, "slug": "lonely-game", "title": "Lonely"}))
        self.game["genres"] = ["not-a-genre"]
        self.game["website"] = "http://insecure.example.com"
        errors, _ = self.collect()
        self.assertTrue(any("lonely-game.yaml: the game has no recipes" in e for e in errors), errors)
        self.assertTrue(any("genres" in e for e in errors), errors)
        self.assertTrue(any("website" in e for e in errors), errors)

    def test_forks_may_add_game_files(self):
        errors, notices = check_pr.problems([("A", "games/real-game.yaml"), ("M", "games/other-game.yaml")])
        self.assertEqual(errors, [])
        self.assertTrue(any("game's details" in n for n in notices))
        errors, _ = check_pr.problems([("A", "games/real-game.json")])
        self.assertTrue(errors)


class ExampleGameTests(unittest.TestCase):
    def triple(self, slugs):
        games = {slug: {"slug": slug, "title": slug} for slug in slugs}
        recipes = {(slug, "dxvk"): (None, {}) for slug in slugs}
        reports = {(slug, "dxvk"): [{"date": "2026-11-07"}] for slug in slugs}
        return games, recipes, reports

    def test_examples_are_listed_until_there_is_a_real_game(self):
        catalogue, examples = build_index.split_examples(*self.triple(["example-dx11-game", "example-legacy-dx9-game"]))
        self.assertEqual(sorted(catalogue[0]), ["example-dx11-game", "example-legacy-dx9-game"])
        self.assertEqual(sorted(examples[0]), ["example-dx11-game", "example-legacy-dx9-game"])

    def test_real_games_push_the_examples_out_of_the_catalogue(self):
        catalogue, examples = build_index.split_examples(*self.triple(["example-dx11-game", "guild-wars-2"]))
        self.assertEqual(list(catalogue[0]), ["guild-wars-2"])
        self.assertEqual(list(catalogue[1]), [("guild-wars-2", "dxvk")])
        self.assertEqual(list(catalogue[2]), [("guild-wars-2", "dxvk")])
        self.assertEqual(list(examples[0]), ["example-dx11-game"])

    def test_include_examples_keeps_them(self):
        catalogue, _ = build_index.split_examples(*self.triple(["example-dx11-game", "guild-wars-2"]), include_examples=True)
        self.assertEqual(sorted(catalogue[0]), ["example-dx11-game", "guild-wars-2"])


class MediaTests(unittest.TestCase):
    """media/<slug>/icon.png and media/<slug>/<recipe>.jpg."""

    @staticmethod
    def png(width, height, padding=0):
        import struct
        return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", width, height) + b"\x08\x06\x00\x00\x00" + b"\x00" * padding

    @staticmethod
    def jpeg(width, height, padding=0):
        import struct
        app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00" + b"\x00" * 9
        sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 3) + b"\x00" * 3
        return b"\xff\xd8" + app0 + sof + b"\x00" * padding

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "media/real-game").mkdir(parents=True)
        self.games = {"real-game": {"slug": "real-game", "title": "Real Game"}}
        self.recipes = {("real-game", "dxvk"): (None, {})}

    def tearDown(self):
        self.tmp.cleanup()

    def collect(self, files):
        for name, data in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        errors: list[str] = []
        with mock.patch.object(build_index, "ROOT", self.root):
            media = build_index.collect_media(self.games, self.recipes, errors)
        return errors, media

    def test_reads_sizes(self):
        self.assertEqual(build_index.image_size(self.png(64, 64)), ("png", 64, 64))
        self.assertEqual(build_index.image_size(self.jpeg(1280, 720)), ("jpeg", 1280, 720))
        self.assertIsNone(build_index.image_size(b"GIF89a"))

    def test_valid_pictures_reach_the_index(self):
        errors, media = self.collect({
            "media/real-game/icon.png": self.png(256, 256),
            "media/real-game/dxvk/1.jpg": self.jpeg(1280, 720),
            "media/real-game/dxvk/2.jpg": self.jpeg(800, 600),
        })
        self.assertEqual(errors, [])
        self.assertEqual(media["real-game"], {"icon": "media/real-game/icon.png", "screenshots": {"dxvk": ["media/real-game/dxvk/1.jpg", "media/real-game/dxvk/2.jpg"]}})
        recipes = {("real-game", "dxvk"): (ROOT / f"recipes/example-dx11-game/{D3DMETAL}.yaml", BASE)}
        with mock.patch.object(build_index, "ROOT", ROOT):
            index, _ = build_index.build_index(self.games, recipes, {}, "https://github.com/x/y", media)
        self.assertEqual(index["games"][0]["icon"], "media/real-game/icon.png")
        self.assertEqual(index["games"][0]["recipes"][0]["screenshots"], ["media/real-game/dxvk/1.jpg", "media/real-game/dxvk/2.jpg"])

    def test_rejects_bad_pictures(self):
        for files in [
            {"media/real-game/icon.png": self.jpeg(256, 256)},                 # not a PNG
            {"media/real-game/icon.png": self.png(300, 200)},                  # not square
            {"media/real-game/icon.png": self.png(512, 512)},                  # too big
            {"media/real-game/icon.png": self.png(64, 64, padding=300_000)},  # too many bytes
            {"media/real-game/dxvk/1.jpg": self.png(1280, 720)},               # not a JPEG
            {"media/real-game/dxvk/1.jpg": self.jpeg(2560, 1440)},             # too wide
            {"media/real-game/other/1.jpg": self.jpeg(1280, 720)},             # no such recipe
            {"media/real-game/dxvk/2.jpg": self.jpeg(1280, 720)},              # gap: no 1.jpg
            {"media/real-game/dxvk/4.jpg": self.jpeg(1280, 720)},              # at most three
            {"media/real-game/dxvk.jpg": self.jpeg(1280, 720)},                # old flat layout
            {"media/other-game/icon.png": self.png(64, 64)},                   # no such game
            {"media/real-game/notes.txt": b"hello"},
            {"media/real-game/deeper/icon.png": self.png(64, 64)},
        ]:
            with self.subTest(files=list(files)):
                for old in sorted(self.root.glob("media/**/*"), reverse=True):
                    old.rmdir() if old.is_dir() else old.unlink()
                errors, _ = self.collect(files)
                self.assertTrue(errors)

    def test_forks_may_add_pictures(self):
        errors, notices = check_pr.problems([("A", "media/real-game/icon.png"), ("A", "media/real-game/real-game-0123abcd/1.jpg"), ("D", "media/real-game/real-game-0123abcd/3.jpg")])
        self.assertEqual(errors, [])
        self.assertEqual(len(notices), 2, "Screenshots get a reminder to look at them; removals are noted")
        for change in [("A", "media/real-game/icon.gif"), ("A", "media/real-game/banner.png"), ("D", "media/real-game/icon.png"),
                       ("A", "media/real-game/dxvk.jpg"), ("A", "media/real-game/real-game-0123abcd/4.jpg"), ("A", "media/real-game/dxvk/1.jpg")]:
            with self.subTest(change=change):
                self.assertTrue(check_pr.problems([change])[0])


class IssueConversionTests(unittest.TestCase):
    BODY = "\n\n".join([
        "### Game slug\n\nexample-dx11-game",
        f"### Recipe ID\n\n{D3DMETAL}",
        "### Rating\n\n4",
        "### Crashed\n\nNo",
        "### Chip\n\nApple M4",
        "### Chip family\n\nM4",
        "### Chip tier\n\nBase",
        "### GPU cores\n\n10",
        "### Memory (GB)\n\n16",
        "### macOS version\n\n27.1",
        "### Rosetta available\n\ntrue",
        "### Wine build\n\n_No response_",
        "### Graphics layer\n\nd3dmetal@4.0",
        "### Notes\n\nRuns well.",
    ])

    def test_form_round_trip(self):
        fields = issue_to_report.parse_form(self.BODY)
        report = issue_to_report.build_report(fields, 42, "2026-11-05T10:00:00Z")
        self.assertEqual(list(validator("report.schema.json").iter_errors(report)), [])
        self.assertEqual(report["hardware"]["gpu_cores"], 10)
        self.assertEqual(report["components"], {"graphics": "d3dmetal@4.0"})
        self.assertEqual(report["date"], "2026-11-05")
        self.assertEqual(report["stars"], 4)
        self.assertFalse(report["crashed"])
        self.assertNotIn("measured", report, "The web form's reports aren't measured")

    def test_form_accepts_zero_stars(self):
        body = self.BODY.replace("### Rating\n\n4", "### Rating\n\n0 - unplayable")
        report = issue_to_report.build_report(issue_to_report.parse_form(body), 42, "2026-11-05T10:00:00Z")
        self.assertEqual(report["stars"], 0)
        self.assertEqual(list(validator("report.schema.json").iter_errors(report)), [])

    def test_reads_distillers_yaml_block(self):
        report = {
            "schema": 3, "game": "example-dx11-game", "recipe": D3DMETAL, "stars": 5, "crashed": False,
            "hardware": {"chip": "Apple M4", "chip_family": "M4", "chip_tier": "Base", "memory_gb": 16, "macos": "27.1", "rosetta": True},
            "measured": {"seconds": 300, "fps_avg": 61.2, "fps_1pct_low": 44.0, "histogram": [0, 5, 90, 5, 0, 0, 0, 0]},
            "date": "1999-01-01", "issue": 1, "owner": "someone",
        }
        body = "Filed by Distiller.\n\n```yaml\n" + yaml.safe_dump(report) + "```\n"
        converted = issue_to_report.report_from_issue(body, 77, "2026-12-04T10:00:00Z")
        self.assertEqual(list(validator("report.schema.json").iter_errors(converted)), [])
        self.assertEqual(converted["issue"], 77, "From the issue, not the block")
        self.assertEqual(converted["date"], "2026-12-04")
        self.assertNotIn("owner", converted, "Only the report's own fields")
        self.assertEqual(converted["measured"]["fps_avg"], 61.2)
        broken = issue_to_report.report_from_issue("```yaml\n- not: a report\n```", 78, "2026-12-04")
        self.assertTrue(list(validator("report.schema.json").iter_errors(broken)))

    def test_rejects_path_traversal_in_slug(self):
        body = self.BODY.replace("example-dx11-game", "../../.github")
        report = issue_to_report.build_report(issue_to_report.parse_form(body), 7, "2026-11-05")
        self.assertTrue(list(validator("report.schema.json").iter_errors(report)))

    def test_main_writes_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            event = Path(tmp) / "event.json"
            event.write_text(json.dumps({"issue": {"number": 9999, "body": self.BODY, "created_at": "2026-11-05T00:00:00Z"}}))
            sys.argv = ["issue_to_report.py", "--event", str(event)]
            os.environ.pop("GITHUB_OUTPUT", None)
            target = ROOT / f"reports/example-dx11-game/{D3DMETAL}/issue-9999.yaml"
            try:
                self.assertEqual(issue_to_report.main(), 0)
                self.assertTrue(target.exists())
                errors: list[str] = []
                build_index.collect(errors)
                self.assertEqual(errors, [])
            finally:
                target.unlink(missing_ok=True)


BOTTLE_STAGE = next(load_yaml(path) for path in ROOT.glob("stages/example-launcher/*.yaml"))
LAUNCH_STAGE = next(load_yaml(path) for path in ROOT.glob("stages/example-game-launcher/*.yaml"))
STAGED = next(load_yaml(path) for path in ROOT.glob("recipes/example-launcher-game/*.yaml"))


def stage_errors(data) -> list:
    return list(validator("stage.schema.json").iter_errors(data))


class StageSchemaTests(unittest.TestCase):
    """stages/: launchers that game recipes use by reference."""

    def test_examples_are_valid(self):
        self.assertEqual(stage_errors(BOTTLE_STAGE), [])
        self.assertEqual(stage_errors(LAUNCH_STAGE), [])
        self.assertEqual(recipe_errors(STAGED), [])

    def test_a_bottle_stage_sets_up_the_bottle_and_says_how_to_start_games(self):
        for key in ["installer", "stack", "launch", "games"]:
            with self.subTest(missing=key):
                self.assertTrue(stage_errors({k: v for k, v in BOTTLE_STAGE.items() if k != key}))
        self.assertTrue(stage_errors({**BOTTLE_STAGE, "skip_args": ["--x"]}), "skip_args are for launch stages")
        self.assertTrue(stage_errors({**BOTTLE_STAGE, "games": {**BOTTLE_STAGE["games"], "launch": ["-launch"]}}),
                        "Starting a game needs its {id}")

    def test_a_launch_stage_adds_only_to_the_games_launch(self):
        for key, value in [("stack", BOTTLE_STAGE["stack"]), ("prefix", {"windows": "win10"}), ("installer", BOTTLE_STAGE["installer"]),
                           ("install", [{"winetricks": ["xact"]}]), ("games", BOTTLE_STAGE["games"])]:
            with self.subTest(key=key):
                self.assertTrue(stage_errors({**LAUNCH_STAGE, key: value}))
        for program in ["C:\\Games\\x.exe", "/etc/x", "../x.exe", "a/../../x.exe", "~/x"]:
            with self.subTest(program=program):
                self.assertTrue(stage_errors({**LAUNCH_STAGE, "program": program}))

    def test_stages_are_data_only(self):
        self.assertTrue(stage_errors({**BOTTLE_STAGE, "env": {"DYLD_INSERT_LIBRARIES": "x"}}))
        self.assertTrue(stage_errors({**BOTTLE_STAGE, "install": [{"shell": "rm -rf /"}]}))
        self.assertTrue(stage_errors({**BOTTLE_STAGE, "installer": {"url": "http://example.com/x.exe"}}))

    def test_a_staged_recipe_is_schema_5_with_no_bottle_settings(self):
        self.assertTrue(recipe_errors({**STAGED, "schema": 4}))
        for key, value in [("stack", BASE["stack"]), ("prefix", {"windows": "win10"}), ("install", [{"winetricks": ["xact"]}])]:
            with self.subTest(key=key):
                self.assertTrue(recipe_errors({**STAGED, key: value}))
        self.assertTrue(recipe_errors({**STAGED, "launch": {"exe": "C:\\x.exe"}}), "The launcher starts the game")
        self.assertTrue(recipe_errors({**STAGED, "game": {**STAGED["game"], "installer": {"url": "https://example.com/x.exe"}}}))
        self.assertTrue(recipe_errors({**STAGED, "overlays": [{"when": {"memory_gb": "<16"}, "registry": [{"key": "HKCU\\X", "values": {}}]}]}))
        self.assertEqual(recipe_errors({**STAGED, "overlays": [{"when": {"memory_gb": "<16"}, "env": {"DXMT_CONFIG": "x"}, "args": ["-low"]}]}), [])

    def test_recipes_without_stages_stay_schema_4(self):
        self.assertTrue(recipe_errors({**BASE, "schema": 5}), "So Distiller 1.2 still reads them")
        self.assertTrue(recipe_errors(with_change(lambda d: d["launch"].update({"program": "x.exe"}))))
        self.assertTrue(recipe_errors({k: v for k, v in BASE.items() if k != "stack"}))


class StagedRecipeTests(unittest.TestCase):
    """build_index.py on games their launchers install."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "schema").mkdir()
        for name in ["recipe.schema.json", "report.schema.json", "game.schema.json", "stage.schema.json"]:
            (self.root / "schema" / name).write_text((ROOT / "schema" / name).read_text())
        self.bottle = copy.deepcopy(BOTTLE_STAGE)
        self.launch = copy.deepcopy(LAUNCH_STAGE)
        self.recipe = copy.deepcopy(STAGED)
        self.game = load_yaml(ROOT / "games/example-launcher-game.yaml")

    def tearDown(self):
        self.tmp.cleanup()

    def ref(self, stage):
        return f"{stage['launcher']['slug']}/{stage['id']}"

    def collect(self, rehash=True):
        for folder in ["games", "recipes", "stages", "reports"]:
            shutil.rmtree(self.root / folder, ignore_errors=True)
        if rehash:
            for stage in (self.bottle, self.launch):
                stage["id"] = config.stage_id(stage)
            self.recipe["stages"][0]["uses"] = self.ref(self.bottle)
            self.recipe["stages"][1]["uses"] = self.ref(self.launch)
            stages = {self.ref(s): s for s in (self.bottle, self.launch)}
            self.recipe["id"] = config.configuration_id(self.recipe, stages=stages)
        for stage in (self.bottle, self.launch):
            path = self.root / "stages" / f"{self.ref(stage)}.yaml"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(yaml.safe_dump(stage))
        slug = self.recipe["game"]["slug"]
        (self.root / "recipes" / slug).mkdir(parents=True)
        (self.root / "recipes" / slug / f"{self.recipe['id']}.yaml").write_text(yaml.safe_dump(self.recipe))
        (self.root / "games").mkdir()
        (self.root / "games" / f"{slug}.yaml").write_text(yaml.safe_dump(self.game))
        (self.root / "reports").mkdir()
        errors: list[str] = []
        with mock.patch.object(build_index, "ROOT", self.root), mock.patch("common.ROOT", self.root):
            result = build_index.collect(errors)
            stages = build_index.collect_stages([])
        return errors, result, stages

    def test_valid_chain_reaches_the_index(self):
        errors, (games, recipes, reports), stages = self.collect()
        self.assertEqual(errors, [])
        with mock.patch.object(build_index, "ROOT", self.root):
            index, details = build_index.build_index(games, recipes, reports, "https://github.com/nullfx/distiller-recipes", stages=stages)
        entry = index["games"][0]["recipes"][0]
        self.assertEqual(entry["graphics"], "d3dmetal", "Older apps read the bottle stage's graphics")
        self.assertEqual([use["uses"] for use in entry["stages"]], [self.ref(self.bottle), self.ref(self.launch)])
        self.assertEqual({stage["kind"] for stage in index["stages"]}, {"bottle", "launch"})
        self.assertEqual(index["stages"][0]["games"], ["example-launcher-game"])
        self.assertEqual(set(details["example-launcher-game"]["recipes"][0]["stage_files"]), {self.ref(self.bottle), self.ref(self.launch)})

    def test_a_stage_id_is_its_content(self):
        self.bottle["id"] = config.stage_id(self.bottle)
        self.bottle["prefix"]["windows"] = "win11"
        errors, _, _ = self.collect(rehash=False)
        self.assertTrue(any("doesn't match the stage's content" in e for e in errors), errors)

    def test_the_chain_must_hold_together(self):
        cases = [
            (lambda: self.recipe["stages"].reverse(), "the first stage defines the bottle"),
            (lambda: self.recipe["stages"][0].update({"with": {"id": "not-a-number"}}), "isn't a Example Launcher game ID"),
            (lambda: self.recipe["stages"][0].pop("with"), "give the game's Example Launcher ID"),
            (lambda: self.launch.pop("skip_args"), "can't be skipped"),
        ]
        for change, message in cases:
            with self.subTest(message=message):
                self.setUp()
                change()
                if message == "the first stage defines the bottle":
                    for stage in (self.bottle, self.launch):
                        stage["id"] = config.stage_id(stage)
                    self.recipe["stages"] = [{"uses": self.ref(self.launch), "with": {"skip": True}}, {"uses": self.ref(self.bottle), "with": {"id": "1"}}]
                    errors, _, _ = self.collect(rehash=False)
                else:
                    errors, _, _ = self.collect()
                self.assertTrue(any(message in e for e in errors), errors)

    def test_a_missing_stage(self):
        self.bottle["id"] = config.stage_id(self.bottle)
        self.launch["id"] = config.stage_id(self.launch)
        self.recipe["stages"][0]["uses"] = "example-launcher/example-launcher-00000000"
        errors, _, _ = self.collect(rehash=False)
        self.assertTrue(any("doesn't exist" in e for e in errors), errors)


if __name__ == "__main__":
    unittest.main(verbosity=1)

# Contributing recipes and reports

## Games, configurations and variants

A game (`games/<game-slug>.yaml`) has **configurations**: ways to run it. A configuration is the mix of

- the Wine distribution (`stack.runner.source`, else `stack.runner.family`) and its version, when the recipe pins one (`stack.runner.version`);
- the graphics layer (`stack.graphics`) and its version, when pinned (`stack.graphics_version`);
- a Direct3D wrapper and a Vulkan driver, when the recipe uses them (`stack.wrapper`, `stack.vulkan_driver`, and their versions when pinned);
- the winetricks components it installs (`prefix.winetricks` and `winetricks` steps);
- the Macs it's built for, when it says (`target`: `min_memory_gb`, `max_memory_gb`, `chip_tier`, `min_gpu_cores`).

Its ID is the game's slug and the first 8 hex characters of a hash of those (`scripts/configuration_id.py`): `guild-wars-2-3f9a1c07`. Distiller makes it, and Validate checks it, so nobody types an ID and the same setup gets the same ID on every Mac. A `min_version` is a floor, not a configuration, so it isn't part of the ID; nor are launch options, environment variables, registry settings or DLL overrides. (Should two different configurations of a game ever share the first 8 characters, the later one uses 12.)

Recipes with the same configuration but other settings are **variants**, numbered from 2: `guild-wars-2-3f9a1c07-2`. They sit beside the first and never replace it, each with its own reports. A variant has to differ from the others in more than its name or notes. To change a recipe, its authors edit it; anyone else adds a variant.

Every published recipe has a **revision**, the first 12 hex characters of the file's SHA-256, and reports record the revision they ran. When a recipe changes, its older reports still count, and are shown as from before the change.

## Games a launcher installs: stages

Some games are installed and started by a launcher: Steam, Battle.net, or a launcher that comes with the game (sometimes started by Steam in turn). Their recipes (`schema: 5`) don't set up Wine themselves. They name **stages**, outermost first, like `uses:` in GitHub Actions:

```yaml
stages:
  - uses: steam/steam-3f9a1c07        # stages/steam/steam-3f9a1c07.yaml: the bottle
    with: { id: "1086940" }           # the game's Steam app ID
  - uses: larian/larian-91c0d2aa      # a launcher the game comes with
    with: { skip: true }              # start the game without it
launch:
  program: bin/bg3_dx11.exe           # the game itself, in the folder the launcher installed it to
  args: ["-dx11"]
```

- A **bottle stage** (`kind: bottle`) is one way to run a launcher: its official installer, Wine and graphics, Windows settings, and how it installs (`games.install`) and starts (`games.launch`) a game by its ID. Every game that uses it shares one bottle in Distiller, so only the stage changes anything that affects the whole bottle. A game that needs a different bottle setting uses (or adds) a different bottle stage.
- A **launch stage** (`kind: launch`) is a launcher that runs inside that bottle: its program in the game's folder, any arguments it adds, and `skip_args` if the game can start without it.
- A staged recipe adds only what applies to its own game: `launch.program`, launch arguments, environment, and overlays of those. It has no `stack`, `prefix` or `install`.

A stage's ID is its launcher's slug and a hash of its content, without its `name`, `notes` and `authors` (`python3 scripts/configuration_id.py --stage <file>`). A changed stage is a new stage, and recipes move to it by naming it. A staged recipe's configuration is its bottle stage's Wine, graphics and winetricks, plus the stages it uses, so the same game under two Steam setups is two configurations, each with its own reports. The game's launcher ID and `skip` are settings: recipes that differ only in those are variants.

Distiller submits a game and any stages it needs that aren't here yet in one pull request. The maintainer reviews every new or changed bottle stage, because many games will depend on it.

## Reporting how a game ran

Use **Report How It Ran** in the Distiller app. A report has your rating (0 to 5 stars: how it was to play), whether the game crashed, your Mac, and, when you recorded the session with **Record Performance**, its measured frame rates. Signed in to GitHub, Distiller files it as an issue here with everything included; without signing in, it opens the **Report** issue form (rating, crashes and your Mac, not measured). A maintainer labels the issue and a workflow turns it into a pull request.

Each report is scored 0 to 100 (`scripts/scoring.py`):

| Part | Points | From |
| --- | --- | --- |
| Performance | 60 | 40 × average FPS (up to 60) / 60, plus 20 × 1% low (up to 45) / 45 |
| Smoothness | 20 | the share of frames at 30 FPS or faster |
| Stability | 10 | 10 unless it crashed |
| Rating | 10 | 2 per star (0 to 5 stars) |

A report that wasn't measured (for example a game drawing with OpenGL, which Distiller can't time yet) scores from stability and rating only, scaled to 100, and is shown as not measured. A recipe's score is the average of its reports', for each kind of Mac and overall, from the first report.

Which recipe is shown first also depends on how many people reported it: the ranking number (`ranked` in the index) is the average score pulled toward 50 as if it had three more reports of 50. One perfect report ranks about 62; hundreds of reports averaging 80 rank about 80. The score shown stays the plain average.

## Submitting a recipe from Distiller

The easiest way: in Distiller choose **Create Recipe…**, test the game, then **Submit to Community…**. The app forks this repository to your GitHub account and opens a pull request for you. You need a GitHub account; the app asks for access to public repositories only.

## Writing a recipe by hand

1. If the game is new, add `games/<game-slug>.yaml` (see `schema/game.schema.json` and the examples in `games/`): its title, publisher, a one-paragraph description in your own words, and the official installer: its link, its download page, or both. Recipes' `game.title` and `game.installer` must match it.
2. Copy an example from `recipes/` into `recipes/<game-slug>/`, set `schema: 4` and your settings, then get its ID with `python3 scripts/configuration_id.py <file>` (add `-2`, `-3`… if that configuration is already here with other settings). Set `id` to it and name the file `<id>.yaml`. The folder name must equal `game.slug`.
3. Test it on your own Mac: `distiller recipe validate <file>`, then `distiller install <file>` and `distiller launch <game-id>`.
4. Run `python3 scripts/build_index.py --check`.
5. Open a pull request.

## Sources (Wine builds, graphics layers, winetricks, wrappers and Vulkan drivers)

Recipes name the Wine build they were checked with by its family (`stack.runner.family`). The standard families are `winehq` (WineHQ's releases, built for macOS by Gcenx), `crossover` (CodeWeavers' published CrossOver sources) and `sikarugir` (Sikarugir's Wine), plus `any`. Each family has one or more sources, one file each in `components/wine/<tag>.yaml` (graphics layers in `components/graphics/`, winetricks in `components/winetricks/`; `schema/component.schema.json` describes the format), and one source per family is `recommended`: the one Distiller uses unless a recipe names another. A recipe may pin a source (`stack.runner.source`, such as `wine-staging`) and an exact version (`stack.runner.version`) when a game only works with it.

A source says who publishes it, its homepage and licence (SPDX), where new versions appear (`watch`: the publisher's GitHub releases with a file pattern whose first group is the version, a tag pattern for source archives, or a Homebrew cask or formula), and, for builds that leave out common libraries, which other Wine source supplies them (`libraries_from`). It also lists the `versions` Distiller may download, oldest first, each with its address and SHA-256. Distiller downloads only those, so it never asks GitHub or Homebrew itself, and a version a game stays on can always be downloaded again. A version that doesn't work keeps its entry and says why (`problem`); Distiller won't choose it on its own.

New versions arrive as pull requests from the **Update components** workflow, which runs daily: it looks where each source's `watch` says, takes GitHub's or Homebrew's published checksum (or downloads the file and computes one), and opens one pull request per source. A maintainer checks and merges it.

A recipe whose family has no source can't be shared (Validate checks this): add the source in the same pull request. A Wine build only some players have, such as one made from Apple's Game Porting Toolkit, belongs in local recipes. When you install a recipe naming a build Distiller doesn't know, Distiller asks you to describe its source, downloads and checks it, and can submit it as a pull request.

A source is a program that runs on players' Macs, so the rules are stricter than for recipes, and a maintainer reviews every one:

- **From its publisher only**: their own GitHub releases or tags (or the Homebrew package that downloads from them), never a mirror or a re-upload.
- **Complete**: everything it needs is in its download or comes from another source (`libraries_from`).
- **Licence declared**: Wine and builds of it are LGPL-2.1-or-later.
- **D3DMetal**: Distiller and this repository never include Apple's software. If a build includes D3DMetal, its publisher answers for that under Apple's terms, and the source must say so (`contains_d3dmetal: true`) so players are told before downloading it.
- From forks, sources can only be added; changing or removing a published source needs a maintainer.

### Direct3D wrappers and Vulkan drivers

Two more kinds of source sit around the graphics layer, and anyone can add one with a pull request, without changes to Distiller:

- A **wrapper** (`components/wrapper/<tag>.yaml`) takes over older graphics APIs a game uses (`provides.accepts`: `ddraw`, `d3d8`, `d3d9`, `glide`) and draws with Direct3D 11 or 12 (`provides.outputs`), which the game's graphics layer then takes to Metal. Every layer provides Direct3D 11; only D3DMetal provides Direct3D 12. For example, a Direct3D 9 game → a wrapper → DXMT → Metal. None is listed yet: add one once you've seen it run a game on a Mac.
- A **Vulkan driver** (`components/vulkan/<tag>.yaml`) replaces the one a Wine build ships, for DXVK and Vulkan games. MoltenVK is one.

Each says how Distiller puts its download to use in `apply`, a fixed set of steps that are data only, like a recipe:

- `dlls`: Windows DLLs from the download copied into the game's bottle (`system32` for 64-bit, `syswow64` for 32-bit) and set to native for that game's launches only;
- `config`: an INI-style settings file from the download copied into the Windows user's `AppData\Roaming`, with `set` changing `section.key` values (such as a wrapper's output API);
- `icd`: a Vulkan driver's manifest in the download, which Distiller points the Vulkan loader at for the game's launches.

Paths stay inside the download and the bottle. When a file's name doesn't carry its version (`MoltenVK-macos.tar`) or carries it differently from the release (`tool_2_1.zip` in release `2.1.0`), `watch.github_release.release` is a pattern for the release's tag, whose first group is the version.

Only list a wrapper or driver you've seen work: describe the game, the Mac and the setup in the pull request. (dgVoodoo2 was tried on Guild Wars Reforged with DXMT, and the game refused its Direct3D 9, so it isn't listed.) A recipe that uses one names it in `stack.wrapper` or `stack.vulkan_driver` (optionally pinning `…_version`) and is `schema: 6`, so versions of Distiller that can't apply it refuse the recipe rather than run without it. A wrapper's output must be something the recipe's graphics layer provides (Validate checks this). Like any source, a wrapper or driver comes from its publisher's own releases, unmodified; Distiller downloads it when a game needs it and never ships it. Its licence is the publisher's: an SPDX identifier, or `LicenseRef-<name>` for terms of the publisher's own.

## Pictures

Each game can have an icon, `media/<game-slug>/icon.png` (a square PNG, 32–256 pixels, at most 256 KB), and each recipe up to three screenshots, `media/<game-slug>/<configuration-id>/1.jpg` to `3.jpg` (JPEGs 320–1920 pixels wide, at most 900 KB each; numbered from 1 without gaps; 1 is the cover). Screenshots are optional. A game's page in the catalogue and the app's Community tab shows the screenshots of all its recipes together (every recipe's cover first, in ranking order, up to nine), each labelled with the setup it was captured with, so a recipe without its own still shows the game. Distiller makes them during the community check: it reads the icon from the installed game's program, and while the game runs a small panel (or ⌃⌥⌘S from inside the game) captures its window whenever it shows something worth sharing (macOS asks once for Screen Recording permission), and unless you turn it off it also captures the window every 45 seconds, offered only if you capture none yourself. For full-screen play on one display, the panel can shrink to a small overlay with a capture button, and `distiller capture` in Terminal captures too. After the check, Play and Capture in the Submit window starts the game again for more. In the Submit window you pick up to three captures and the cover, and can leave the icon out. A game's icon is added with its first recipe and kept after that; a recipe's screenshots are replaced when the recipe is revised.

Pictures show the publisher's artwork. They're here only to identify the game, they stay the publisher's property, and they aren't covered by this repository's MIT license. Only submit screenshots you captured yourself, of the game itself, with nothing personal on screen (account names, chat). No artwork copied from websites or stores.

To improve someone else's recipe without replacing it, add a variant (same configuration, other settings) or a new configuration, with `forked_from: <game-slug>/<configuration-id>` naming the one you started from.

## Rules

Recipes are data. They can download files, change the prefix and run Windows programs inside Wine, but they cannot run commands on the Mac. The schema enforces this:

- Paths must start with `cache/`, `drive_c/` or `C:\` and may not contain `..`.
- Downloads must use HTTPS and include a SHA-256 checksum.
- Winetricks verbs must be on the allowlist in `schema/recipe.schema.json`.
- Environment variables are limited to Wine and graphics-layer tuning (`WINE*`, `DXVK_*`, `DXMT_*`, `MTL_*`, `D3DM_*`, `MVK_*`, `VKD3D_*`), excluding the ones that redirect Wine.

Beyond what the schema can check:

- **Official installers only.** A shared recipe installs the game from its publisher's official, publicly available installer, recorded in `game.installer.url` (with the publisher's download page in `game.installer.page`, optionally, so players can always find it), and downloads nothing else of the game. Some publishers have no link that works on its own (it needs the page's cookies, or expires): then `game.installer` has only its `page`, and the recipe has a `user_download` step instead of a `download`, so each player downloads the installer from that page in Distiller's browser and Distiller checks it the same way before installing. That needs `schema: 2`, and a `user_download` may only use the game's own download page. Downloads are verified by `sha256`, by their publisher's signature (`signer:`, the code-signing certificate's name, such as "Valve Corp."; checked as of the signature's timestamp), or both. With both, either passing is enough: the checksum while the publisher keeps serving the same file, the signature once they ship a new one, so the recipe keeps working. A `signer` alone needs `schema: 2`, both need `schema: 3`. For an installer whose file changes with every release (a game launcher's), set `game.installer.updates: true`: it must then be signed. Distiller fills these in from its community check. Never a mirror, a re-hosted copy or the game's files. Downloads otherwise are for official patches and runtimes from their publishers. (Players can still use their own copy locally with `user_file` or `user_folder`; Distiller swaps that for the official installer when they share.)
- **Proven before it's shared.** Distiller's community check installs the game from that installer in a fresh bottle, starts it, and asks the contributor whether it reached its login or menu. Distiller only submits recipes that passed, and records the installer's SHA-256. If the publisher replaces the installer, the recipe needs a new check and an updated checksum.
- **Wine is not a sandbox.** Windows programs run with the player's permissions. Only reference installers and patches from sources you trust.
- **Hardware overlays should come from evidence.** Note which Mac you tested an overlay on.

Contributions are licensed under this repository's MIT license, except pictures in `media/` (see above).

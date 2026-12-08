# Leonida Presence

Show **Playing Grand Theft Auto VI** on your Discord profile while you play, with the elapsed timer and cover
art, and nothing running inside your game.

Discord already has a game entry called *Grand Theft Auto VI* — but it ships with an **empty executable list**,
so Discord can never detect it on its own and your status stays blank. This tool fills that gap: it watches for
the game window and pushes the presence over Discord's local RPC socket. It does not touch the game, inject
anything, or talk to the network.

> Unofficial community tool. Not affiliated with Rockstar Games, Take-Two Interactive, or Discord. It ships no
> game files and no game artwork.

**Platform:** Windows 10/11 x64 · **Python:** none for the exe build (3.11+ only for the source route) · **Dependencies:** none (standard library only)

**Contents:** [What you get](#what-you-get) · [Who this works for](#who-this-works-for) · [One-click](#one-click-windows-x64) · [From source](#from-source) · [Discord settings](#two-discord-settings-you-must-turn-on) · [Cover art](#the-full-card-with-cover-art-about-3-minutes) · [Background](#run-it-in-the-background) · [Other builds](#other-runtimes-and-titles) · [Troubleshooting](#troubleshooting) · [Privacy](#privacy) · [Uninstall](#uninstall) · [How it works](#how-it-works) · [License](#license)

**Testing:** the test suite has been run only on the author's Windows 11 machine with Python 3.13, and the exe
build only on that machine, with PyInstaller 6.22.3. Python 3.11 and 3.12 are the intended minimum, not measured
targets. The `release` workflow builds the exe from a `v*` tag: the `v0.1` run built and attached it, and the
downloaded artefact was smoke-tested here (`docs/EVIDENCE.md` row 44).

**Status:** v0.1 released — [Releases](https://github.com/erdemcisse/leonida-presence/releases) carries the exe built by the `release` workflow. Run against a real client. On 2026-12-08 the `official` profile rendered a card on the author's
profile: pipe `discord-ipc-0`, handshake accepted, the card cleared 21 ms after the game window closed and came
back when the game was restarted, and it cleared on `presence.cmd stop` as well (`docs/EVIDENCE.md`, rows 30–34
and 40–43). Detection is measured on one runtime build
(4.0.4); the `own` profile and the `name` override have not been seen rendered yet (gate E1). The manual
checklist for repeating the live pass is [docs/VERIFY-LIVE.md](docs/VERIFY-LIVE.md).

## What you get

![The card on a Discord profile: Playing, Grand Theft Auto VI, Story Mode, 1:43](docs/card.png)

That is a real card from the `official` profile, card cropped, nothing else edited (`docs/EVIDENCE.md` row 42).

| | Verified offline | Needs a live Discord client |
|---|---|---|
| Presence card — profile, member list, "Playing…" | exact `SET_ACTIVITY` frames (fake pipe, dry run) | whether the card appears |
| Name, cover art, elapsed timer | `name`/`assets` sent on `profile: "own"`; timer from the game's process start | `official` renders name, details, timer and cover art the client supplies (live, rows 30–34, 42); `own` and the `name` override are unmeasured |
| Runtime builds of the same title | a window matches on **class or exe**, so a fork that renames either one still works (rows 35–36); the class list is measured on 4.0.4 plus a desktop fixture, not on every fork | — |
| Discord restarts and game restarts | reconnect loop and re-send (unit tests) | recovery against a real client |
| ❌ Discord's in-game overlay HUD | not possible — Discord's own game entry is marked as not supporting the overlay |

## Who this works for

- **Same runtime family** (`larp*.exe`, window class `larp` or `sgaWindowClass`): works with no config edit.
- **Gimzzy, CNF, OceanDrive, a renamed fork**: a window counts when **either** its class is listed **or** its
  executable is allowed, so a build that renames one of the two still matches. Run `presence.cmd probe` while it
  is up: `-- selected (class+exe)` is an exact match, `-- selected (exe)` or `-- selected (class)` means one
  signal matched, and an `-- unmatched game-like window:` line names the class or exe to add. That is the whole
  port — nothing is hardcoded.
- **A launcher window** is refused by `exe_deny` (`larp-launcher.exe`, `*-launcher.exe`, `launcher*.exe`) before
  any match, so the launcher screen never sets a card.
- **Any PC** with Windows 10/11, the Discord **desktop** client running, and either the downloaded exe or
  Python 3.11+ (the test suite has only been run on 3.13). Not the browser or mobile app: those have no local
  IPC pipe.
- **`profile: "official"`** needs nothing from the user — Discord's own game entry carries the name. It is the
  path with zero setup, and it is the one confirmed live so far.
- **`profile: "own"`** needs a Discord application you create and its art uploaded (see below), plus its id in
  `config.json`. That is the only way to get your own cover art.
## One-click (Windows x64)

1. Open [Releases](https://github.com/erdemcisse/leonida-presence/releases) and download
   `GTA6Presence.exe`, `Start.cmd` and `Stop.cmd` into one folder.
2. Double-click **Start.cmd**. The card appears the next time the game window does.
3. Double-click **Stop.cmd** to clear the card and stop the watcher.

No Python and no config file: the exe carries the built-in defaults (`profile: "official"`, so Discord's own game
record supplies the name and the art slot). It still needs the Discord **desktop** client running and the two
Activity-Privacy toggles below. Keep `presence.cmd` next to it for `status`, `probe`, `pretend` and
`autostart on`.

The exe is unsigned, so SmartScreen warns the first time: **More info → Run anyway**, or build it yourself with
`build-exe.cmd` (or the `release` workflow, which builds it on a `v*` tag).

## From source


```powershell
git clone https://github.com/erdemcisse/leonida-presence.git
cd leonida-presence
copy config.example.json config.json
python bridge.py --probe        # optional: confirm your game window is detected
python bridge.py                # run in the foreground to watch it work
```

Then start the game. The card appears when the game window does and clears when it closes.

## Two Discord settings you must turn on

The bridge cannot detect these, and without them nothing is displayed no matter what it sends:

1. **Settings → Activity Privacy → Share your detected activities with others** — on
2. **Settings → Activity Privacy → Display current activity as a status message** — on

Also make sure your status is not *Invisible*: that hides the card from everyone.

## The full card, with cover art (about 3 minutes)

The shipped default uses Discord's own entry, so the name is right with zero setup and the client draws its own
cover art (`docs/EVIDENCE.md` row 42). Upload your own image only if you want a different one:

1. Open <https://discord.com/developers/applications> → **New Application**. Name it `Grand Theft Auto VI`
   (duplicates are allowed). If the name is refused, name it anything: `activity.name` in `config.json`
   (default `Grand Theft Auto VI`) is the name in the payload, though whether the client renders the override
   instead of the application's registered name is settled live — `docs/EVIDENCE.md`, gate E1.
2. **Rich Presence → Art Assets** → upload an image you own, and give it the key `gta6`
   (square, 512×512 or larger looks best; the presence slot is small). Use a square image you have the rights
   to; this repo ships none. The bridge never reads the file — Discord serves it — so keep it out of git
   (`art.*` is already ignored).
3. Copy the **Application ID** into `config.json`:

```json
{
  "client_id": "<your application id>",
  "profile": "own",
  "activity": { "details": "Story Mode", "state": null, "large_image": "gta6", "large_text": "Grand Theft Auto VI" }
}
```

`profile: "own"` sends the `name` override plus the `assets` block; `profile: "official"` sends neither and
relies on Discord's record, artwork included. Whether the client honours the `name` override is still the open
half of gate E1.

**Which setting wins:** the value in `config.json` always wins. The built-in default is `official`, and
`config.example.json` ships the same, so a missing or copied config both run `official`; only an explicit
`"profile": "own"` switches to your own application.

## Run it in the background

```powershell
.\Start.cmd                 # same as presence.cmd start, for double-clicking
.\presence.cmd start        # hidden, no console window
.\presence.cmd status       # pipe, handshake state, last acknowledgement, detected window
.\presence.cmd stop
.\presence.cmd autostart on # Startup shortcut, no admin rights, `off` removes it
```

| Command | What it does |
|---|---|
| `Start.cmd` / `Stop.cmd` | double-clickable wrappers around `presence.cmd start` / `stop` |
| `presence.cmd start` / `stop` | run or stop the background watcher |
| `presence.cmd status` | connection state and the last activity acknowledgement |
| `presence.cmd probe` | list every visible window: class, pid, exe, size, title |
| `presence.cmd pretend` | show the card for 60 s without launching the game (test your Discord setup) |
| `presence.cmd autostart on\|off` | manage the Startup shortcut |

## Other runtimes and titles

Detection is driven by `config.json`, not by hardcoded paths:

```json
"detection": {
  "window_class": ["larp", "sgaWindowClass"],
  "exe_allow": ["larp*.exe", "victory.exe", "gimzzy*.exe", "oceandrive*.exe"],
  "exe_deny": ["larp-launcher.exe", "*-launcher.exe", "launcher*.exe"],
  "caption_regex": null,
  "min_width": 640,
  "min_height": 360
}
```

`window_class` takes one name or a list, `exe_allow` takes glob patterns. A visible window of at least
`min_width`×`min_height` matches when **its class is any listed name OR its executable matches any allowed
pattern**. `exe_deny` is checked first and wins over both signals, which is how the launcher screen is kept out.

The two signals cover different forks: the launcher registers `larp`, the 4.0.4 runtime exposes only
`sgaWindowClass`, and the binary is named `larp.exe`, `victory.exe` or `OceanDrive.exe` depending on the build
(`docs/EVIDENCE.md` rows 9 and 35). Requiring both left builds with no card, so either one is enough, and
`presence.cmd probe` prints which signal matched (`-- selected (exe)` / `-- selected (class)`).

If your build matches neither, probe names it while the game is up — `-- unmatched game-like window: class … exe
… title=…` — and prints what to add. `caption_regex` stays an optional extra gate on top (for example
`"(?i)grand theft auto|americas"`) for the rare case where the class alone is not distinctive.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Nothing appears, no errors | One of the two Activity-Privacy toggles is off, or your status is Invisible |
| `handshake rejected` in `logs/bridge.log` | `client_id` is wrong — copy the Application ID again |
| `ERROR … invalid asset` | the art key does not match `large_image` (case-sensitive, lower-case on Discord's side) |
| Card shows the game but not the picture you want | `profile: "official"` shows Discord's own cover art; upload your own under `profile: "own"` (art section above) |
| Game runs, no window matched | `presence.cmd probe` and adjust `window_class` / `exe_allow` / `min_width` |
| Card lingers after the game closed | the watcher was killed hard; `presence.cmd stop` then `start` |
| SmartScreen blocked the exe | it is unsigned: **More info → Run anyway**, or build it from source |
| Works, then stops after a Discord update | the IPC pipe name changed; restart the watcher, it rescans `discord-ipc-0..9` |

Logs: `logs/bridge.log` (rotated, 1 MB × 3).

## Privacy

- No network access. The only outbound path is Discord's **local** named pipe on the same machine.
- No injection, no DLL, no memory reads or writes into the game. It enumerates windows and reads process names.
- No telemetry, no analytics, no accounts, no keys.
- Nothing about your machine leaves it. The `--probe` dump contains local paths — redact them before pasting
  into an issue.

## Uninstall

```powershell
.\presence.cmd autostart off
.\presence.cmd stop
```

Then delete the folder. If you created a Discord application for the artwork, delete it in the developer portal.

## How it works

Short version: window detection → activity payload → `SET_ACTIVITY` over `\\.\pipe\discord-ipc-N`, with a 15 s
keepalive and a reconnect loop. The longer version, including the protocol frames and the reason Discord's
detection cannot be used, is in [docs/DESIGN.md](docs/DESIGN.md); the verified facts and the live test log are
in [docs/EVIDENCE.md](docs/EVIDENCE.md).

## License

GNU General Public License v3.0 — the full text is in [LICENSE](LICENSE).

In plain words: you can run, study, share and modify this program, and you can redistribute it or a modified
version, as long as the source stays available under the same licence and you keep the copyright and warranty
notices. There is no warranty. If you ship the exe in a bundle, ship the source too.

This project is not affiliated with Rockstar Games, Take-Two Interactive or Discord, and no game file or game
artwork is distributed with it.

```
Copyright (C) 2026 erdemcisse

This program is free software: you can redistribute it and/or modify it under the terms of the GNU General
Public License as published by the Free Software Foundation, either version 3 of the License, or (at your
option) any later version.

This program is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the
implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU General Public License
for more details.

You should have received a copy of the GNU General Public License along with this program. If not, see
<https://www.gnu.org/licenses/>.
```

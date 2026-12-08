# Leonida Presence

Shows **Playing Grand Theft Auto VI** on your Discord profile, with a live timer, while you play a GTA VI
community build on Windows.

![The card on a Discord profile: Playing, Grand Theft Auto VI, Story Mode, 1:43](docs/card.png)

*A real card from a live run, cropped and otherwise unedited.*

- **No mods, no injection.** It only looks for the game window and talks to the Discord app on your PC.
- **Nothing to configure.** It uses Discord's own *Grand Theft Auto VI* entry.
- **Clears itself.** The card disappears within a few seconds of closing the game.

> Unofficial community tool. Not affiliated with Rockstar Games, Take-Two Interactive or Discord. It ships no
> game files and no game artwork.

## Quick start

1. Download **`LeonidaPresence-win64.zip`** from the latest
   [release](https://github.com/erdemcisse/leonida-presence/releases/latest) and unzip it into a folder.
   Keep everything in it together, including the `_internal` folder.
2. In Discord, turn on the two settings below.
3. Double-click **`Start.cmd`**, then start the game. Double-click **`Stop.cmd`** to clear the card.

The exe is not signed, so Windows SmartScreen may warn the first time: **More info → Run anyway**. If you would
rather not, [run it from source](#run-from-source).

**Virus scan (v0.2.0, 2026-12-08).** VirusTotal results for the exact release files:

| File | SHA-256 | Result |
|---|---|---|
| [`LeonidaPresence-win64.zip`](https://www.virustotal.com/gui/file/496df8815ef1c5919ebecc6d395831b31b002d595d220114b741dbd5cf2d66d5) | `496df881…2d66d5` | 0 of 62 engines flag it (11 could not scan it) |
| [`GTA6Presence.exe`](https://www.virustotal.com/gui/file/e986996fbc56b28f063db1b9a9007d0748da33f810cdf85171f28a2c1809afbb) inside it | `e986996f…09afbb` | 1 of 69: CrowdStrike Falcon, a 60% machine-learning guess |

Unsigned exes built with PyInstaller often get a guess like this. The exe is built from this repo's source by
the [release workflow](.github/workflows/release.yml), and you can check the hash of your download with
`Get-FileHash LeonidaPresence-win64.zip`.

## Two Discord settings you must turn on

In the Discord **desktop** app (the browser and mobile apps cannot be reached by local programs):

1. **Settings → Activity Privacy → Share your detected activities with others**: on
2. **Settings → Activity Privacy → Display current activity as a status message**: on

Your status must not be *Invisible*, which hides the card from everyone.

## Does it work with my build?

A window counts as the game when **its window class or its executable name** is on the list in `config.json`
(defaults: classes `larp`, `sgaWindowClass`; executables `larp*.exe`, `victory.exe`, `gimzzy*.exe`,
`oceandrive*.exe`). Launcher windows are always ignored.

- **Tested live:** the larp-gimzzy 4.0.4 runtime.
- **Expected to work, not tested live:** other larp, Gimzzy and OceanDrive builds, and renamed forks, because
  only one of the two signals has to match.

To check yours, start the game and run `presence.cmd probe`. You get a `-- selected` line if the window is
detected, and an `-- unmatched game-like window` line naming the class and exe to add if it is not.

## Commands

| Command | What it does |
|---|---|
| `Start.cmd` / `Stop.cmd` | start the background watcher / clear the card and stop it (double-click) |
| `presence.cmd status` | is it running, is Discord connected, which game window it sees |
| `presence.cmd probe` | list the windows on screen and say which one would be picked |
| `presence.cmd pretend` | show the card for 60 s without the game, to test your Discord settings |
| `presence.cmd autostart on` / `off` | start it with Windows (no admin rights needed) |

The log is `logs\bridge.log`, next to the exe.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Nothing appears, no errors | one of the two Discord settings is off, or your status is *Invisible* |
| `presence.cmd is not recognized` or the exe will not start | unzip the whole zip into one folder; don't move `GTA6Presence.exe` out of it |
| Game runs but no card | run `presence.cmd probe` with the game open and add the class or exe it names to `config.json` |
| Card stays after the game closed | the watcher was killed; run `Stop.cmd`, then `Start.cmd` |
| Stopped working after a Discord update | run `Stop.cmd`, then `Start.cmd` |

## Run from source

Needs Python 3.11 or newer; no packages to install.

```powershell
git clone https://github.com/erdemcisse/leonida-presence.git
cd leonida-presence
copy config.example.json config.json
python bridge.py --probe   # optional: check that your game window is found
python bridge.py           # run in the foreground and watch the log
```

`build-exe.cmd` builds the exe yourself with PyInstaller.

## Use your own cover art (optional)

By default the card shows the art from Discord's own game entry. To use your own image:

1. Create an application at <https://discord.com/developers/applications>, named `Grand Theft Auto VI` if
   Discord allows it.
2. Under **Rich Presence → Art Assets**, upload a square image you own with the key `gta6`.
3. Put its **Application ID** in `config.json`:

```json
{
  "client_id": "<your application id>",
  "profile": "own",
  "activity": { "details": "Story Mode", "large_image": "gta6", "large_text": "Grand Theft Auto VI" }
}
```

This `own` profile has not been tested against a live client yet.
Settings in `config.json` always win over the built-in defaults.

## Privacy and safety

- No network access. The only connection is Discord's local pipe on the same PC.
- No injection, no DLL, no reading or writing game memory. It reads window titles, classes and process names.
- No telemetry, no accounts, no keys.
- `presence.cmd probe` prints local paths and window titles; remove them before pasting it anywhere.

## Uninstall

Run `presence.cmd autostart off`, then `Stop.cmd`, then delete the folder.

## How it works

It checks the open windows every 2 s. When the game window appears, it sends `SET_ACTIVITY` to Discord over the
local pipe `\\.\pipe\discord-ipc-N`, re-sends it every 15 s, and clears it when the window closes. Discord can't
do this by itself because its *Grand Theft Auto VI* entry lists no executables to detect.

More detail on the protocol and the detection rules: [docs/DESIGN.md](docs/DESIGN.md).

**Testing:** the test suite has run only on the author's Windows 11 PC with Python 3.13. There is no CI: the
only workflow builds the release exe from a version tag. Python 3.11 and 3.12 are the intended minimum but
untested.

## License

[GPL-3.0](LICENSE) © 2026 erdemcisse.

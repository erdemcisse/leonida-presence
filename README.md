# GTA VI Discord Presence

Aims to show **Playing Grand Theft Auto VI** on your Discord profile while you play, with the elapsed timer and
(on `profile: "own"`) your own uploaded art, and nothing else running in your game.

Discord already has a game entry called *Grand Theft Auto VI* — but it ships with an **empty executable list**,
so Discord can never detect it on its own and your status stays blank. This tool fills that gap: it watches for
the game window and pushes the presence over Discord's local RPC socket. It does not touch the game, inject
anything, or talk to the network.

> Unofficial community tool. Not affiliated with Rockstar Games, Take-Two Interactive, or Discord. It ships no
> game files and no game artwork.

**Platform:** Windows 10/11 · **Python:** 3.11+ · **Dependencies:** none (standard library only)

**Testing:** the test suite has been run only on the author's Windows 11 machine with Python 3.13; there is no
CI and no git remote (`git remote -v` prints nothing), so Python 3.11 and 3.12 are the intended minimum but untested.

**Status:** v0.1. Detection is verified against one running runtime build (4.0.4), and the frames are verified
byte-for-byte against a fake named pipe and a dry-run client. **No Discord client has run against it yet**, so
whether Discord shows the card is unverified; the log, including the gates that have not run, is in
[docs/EVIDENCE.md](docs/EVIDENCE.md). The steps for checking it against a real Discord client are in
[docs/VERIFY-LIVE.md](docs/VERIFY-LIVE.md) (written, not yet run).

## What you get

| | Verified offline | Needs a live Discord client |
|---|---|---|
| Presence card — profile, member list, "Playing…" | exact `SET_ACTIVITY` frames (fake pipe, dry run) | whether the card appears |
| Name, cover art, elapsed timer | `name`/`assets` sent on `profile: "own"`; timer from the game's process start | whether Discord renders them; `official` sends no art |
| Runtime builds of the same title | window class + `larp*.exe`, measured on build 4.0.4 only; other classes are logged | — |
| Discord restarts and game restarts | reconnect loop and re-send (unit tests) | recovery against a real client |
| ❌ Discord's in-game overlay HUD | not possible — Discord's own game entry is marked as not supporting the overlay |

## Install

```powershell
git clone https://github.com/erdemcisse/gta6-discord-presence.git
cd gta6-discord-presence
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

The shipped default uses Discord's own entry, so the name is right with zero setup, but the artwork field is
left to Discord. To use your own image:

1. Open <https://discord.com/developers/applications> → **New Application**. Name it `Grand Theft Auto VI`
   (duplicates are allowed). If the name is refused, name it anything: `activity.name` in `config.json`
   (default `Grand Theft Auto VI`) is the name in the payload, though whether the client renders the override
   instead of the application's registered name is settled live — `docs/EVIDENCE.md`, gate E1.
2. **Rich Presence → Art Assets** → upload an image you own, and give it the key `gta6`
   (square, 512×512 or larger looks best; the presence slot is small). If the game data on this PC already
   carries square art, `copy ..\Game\xbs_logo_480.png art.png` drops a copy in this folder ready to upload;
   `art.*` is git-ignored and the bridge never reads it.
3. Copy the **Application ID** into `config.json`:

```json
{
  "client_id": "<your application id>",
  "profile": "own",
  "activity": { "details": "Story Mode", "state": null, "large_image": "gta6", "large_text": "Grand Theft Auto VI" }
}
```

`profile: "own"` sends the `name` override plus the `assets` block; `profile: "official"` sends neither and
relies on Discord's record.

**Which setting wins:** the value in `config.json` always wins. The built-in default (`own`) only applies to a key
missing from `config.json`; `config.example.json` ships `official`, so a copied example runs `official`.

## Run it in the background

```powershell
.\presence.cmd start        # hidden, no console window
.\presence.cmd status       # pipe, handshake state, last acknowledgement, detected window
.\presence.cmd stop
.\presence.cmd autostart on # Startup shortcut, no admin rights, `off` removes it
```

| Command | What it does |
|---|---|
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
  "exe_allow": ["larp*.exe"],
  "exe_deny": ["larp-launcher.exe"],
  "caption_regex": null,
  "min_width": 640,
  "min_height": 360
}
```

`window_class` takes one name or a list; a window matches when its class equals any entry. The default
list carries both names seen in the wild: the launcher screen registers `larp`, while the 4.0.4 runtime we
measured exposes only `sgaWindowClass` (see `docs/EVIDENCE.md`). If your runtime uses another window class or
executable name, run `presence.cmd probe` while the game is running and copy the values you see. Set `caption_regex` (for example `"Grand Theft Auto|GTA"`) if the window
class is not distinctive enough on its own.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Nothing appears, no errors | One of the two Activity-Privacy toggles is off, or your status is Invisible |
| `handshake rejected` in `logs/bridge.log` | `client_id` is wrong — copy the Application ID again |
| `ERROR … invalid asset` | the art key does not match `large_image` (case-sensitive, lower-case on Discord's side) |
| Card shows the game but no picture | you are on `profile: "official"`; see the art section above |
| Game runs, no window matched | `presence.cmd probe` and adjust `window_class` / `exe_allow` / `min_width` |
| Card lingers after the game closed | the watcher was killed hard; `presence.cmd stop` then `start` |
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

MIT — see [LICENSE](LICENSE).

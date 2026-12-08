# Design

Why this exists, what it talks to, and what was ruled out.

## 1. Why Discord cannot show the game by itself

Discord's client ships a game database (`GET /api/v10/applications/detectable`) and matches a running process
against each entry's `executables` list. The entry for *Grand Theft Auto VI* is present, but:

| Field | Value | Consequence |
|---|---|---|
| `executables` | `[]` | nothing to match — the client can never auto-detect the game |
| `hook` | `true` | third parties may hook the game process |
| `overlay` | `false` | Discord's overlay HUD will not attach |
| `overlay_methods` | `null` | no injection method is registered |

So there is no configuration, registry key or "add a game" path that makes Discord detect this title. The only
supported way to get a game card is for **something that is not the game** to tell Discord the game is running.

## 2. Chosen mechanism: local Rich Presence over IPC

Discord's desktop client listens on Windows named pipes `\\.\pipe\discord-ipc-0` … `discord-ipc-9` (first free
index wins; the pipe is removed when the client exits or updates). A local process can speak a small framed
protocol on that pipe:

```
HANDSHAKE  opcode 0, payload {"v": 1, "client_id": "<application id>"}
FRAME      opcode 1, payload {"cmd": "<CMD>", "args": {...}, "nonce": "<uuid>"}

SET_ACTIVITY  {"pid": <the game's pid>, "activity": { ... }}
```

Rules that the implementation relies on:

- `pid` must be the **game's** process id, not the bridge's. The client uses it for the join/spectate buttons
  and to drop the activity when that process dies.
- Clearing the card is `SET_ACTIVITY` with `"activity": null`.
- `details` and `state` are optional but must be **2–128 characters** when present; `large_text` and
  `small_text` ≤ 128; at most 2 buttons; asset keys are lower-cased by Discord.
- The presence is dropped after ~15 s without an update, so the bridge re-sends the same payload every 15 s
  while the game window is up.

This path needs no OAuth, no bot token, no Discord login, and no network access: the pipe is local.

## 3. Two profiles

| `profile` | `client_id` | Payload extras | Result |
|---|---|---|---|
| `own` | application id created by the user | `name: "Grand Theft Auto VI"` + `assets.large_image` | full card, user's own uploaded art |
| `official` | Discord's own entry `1445160676522856458` | none | correct name; the client draws its own cover art for the app id (seen in a live run), while asset keys of ours would 404 |

`name` is documented to override the displayed application name, which is why the `own` profile can show the
exact title even when the application the user created is called something else. Which profile renders best is
settled by a live run, not by assumption; `own` has not been tested live yet.

## 4. Detection design

`larp`-family runtimes present one game window whose title is the game caption followed by a stats suffix
(`"… | larp <fps> fps <ms> ms/frame …"`, written with `SetWindowTextW` in the GPU host and refreshed every
second). The title changes constantly, so only the window class is a usable signal.

**Measured, 2026-12-08** — the running 4.0.4 runtime registers the class `sgaWindowClass`, not `larp`:
`detect.py --probe` found exactly one such window (pid 25072, `larp.exe`, 2560×1439) and zero windows of class
`larp`; the string `sgaWindowClass` does not appear in `larp.exe`, so the name is built at run time and may
differ per runtime. Detection therefore accepts a **list** (`["larp", "sgaWindowClass"]` by default) and only
ever matches a window whose class is in that list *and* whose executable passes the allow/deny rules. An
earlier claim that `larp` was "found in 23 executables" only counted a string in the binaries, not a registered
window class, and was withdrawn.

Selection order applies **deny before allow**:

1. class name equals one entry of `detection.window_class` (default `["larp", "sgaWindowClass"]`),
2. process executable matches one of `exe_allow` (default `larp*.exe`),
3. and none of `exe_deny` (default `larp-launcher.exe`, which is a control panel, not the game),
4. window is visible and at least `min_width` × `min_height`,
5. optional `caption_regex` must match the title.

The process id comes from `GetWindowThreadProcessId` — that is the pid sent to Discord. When more than one
window passes, the **largest** one wins (ties broken by handle, so the choice is stable across polls); if the
window disappears the card is cleared immediately.

## 5. Artwork and licensing

The bridge never reads, bundles or downloads game artwork. A Discord application's asset must be uploaded by
whoever owns that application, so:

- `profile: "official"` sends no art; the client drew its own cover in the live run,
- `profile: "own"` shows the image the user uploaded to their own app under their own responsibility.

No Rockstar Games or Take-Two asset is distributed with this project. The repository ships code, a JSON config
template and documentation only.

## 6. Non-goals

- Discord overlay HUD inside the game — blocked upstream by `overlay: false`.
- Steam, PlayStation, Xbox or Rockstar Social Club presence.
- Anything that touches the game process: no DLL, no injection, no memory access, no patch.
- Virtual machines, Linux/Proton, or non-Windows hosts in v1.

## 7. Failure modes

| Failure | Behaviour |
|---|---|
| Discord not running / starting later | scanner retries the pipe list with backoff 2 s → 60 s, forever; no error spam |
| Discord restarts or updates | pipe handle closes, reconnect loop re-handshakes and re-sends |
| Game crashes | window disappears → card cleared within one poll interval |
| Bridge restarted mid-session | card restored on the next poll; no duplicate updates |
| Two bridge instances | named mutex `Global\gta6-presence-bridge`; the second exits with a clear message |
| Invalid asset key | Discord answers `ERROR` naming the asset; the frame is logged verbatim, `assets` is stripped and the frame retried once; a second rejection is logged, not looped |
| Any other rejected frame | logged verbatim at ERROR; the same frame is retried after a growing delay (keepalive → 60 s), never every poll |
| Bridge crashed, pid reused | `state.json` carries the bridge's process creation time; `status`/`stop` trust the pid only when it still matches, so `stop` never kills another program |

## 8. Testing strategy

The parts that matter can be tested without Discord: a fake named-pipe server in `tests/` accepts one client,
decodes HANDSHAKE and FRAME, and asserts the exact JSON `rpc.py` writes (handshake, `SET_ACTIVITY` with `name`,
`assets`, `pid`, the nonce echo). Nonce uniqueness and `activity: null` on exit are asserted on the dry-run client
(`tests/test_bridge.py`, `DryRunTests`), not on the pipe. Window detection is exercised against a synthetic window list, and the
bridge prints its payload through a dry-run client, so the whole loop runs with no Discord present.

The 15 s keepalive cadence, the retry-once rule after an asset rejection, the backoff after any other rejection and
a re-`SET` after reconnecting are covered by `tests/test_bridge.py` (`SendTests`) against a recording fake client
and a fake clock. *(Corrected 2026-12-08: this paragraph used to say they were "checked by hand"; no hand check
was ever recorded, and none was possible without a Discord client.)*

What no test here can show is that the real Discord client **accepts** these frames: the fake named pipe proves
framing only. That needs a run against the real client.

## 9. Open questions

1. Does the `name` override render on the current stable client for the `own` profile? (gate E1)
2. Does `profile: "official"` render a card at all for an application the client knows but does not "own"?
   (gate E1)
3. Which pipe index is used when several clients are installed (stable, PTB, Canary)? The scanner handles
   `0..9`; the first successful handshake wins.

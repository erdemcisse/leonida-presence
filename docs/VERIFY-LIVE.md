# Live verification with a Discord client — checklist (NOT RUN)

Status: **written 2026-12-08, not run.** Nothing below has been observed. Every gate it feeds stays `not run` in
`docs/EVIDENCE.md` until you perform the step and add a row with what you saw. Record failures the same way as
passes: the command, the exit code, the log line, and what Discord showed (redact your username and paths).

Before you start: Discord desktop (normal install) running and logged in; Settings → Activity Privacy → both
toggles on; your status not Invisible; a second device or a friend who can look at your profile.

Two things this checklist corrects in the plan it came from:
- The bridge opens the Discord pipe **only when it has a game window** (real or pretended). With the game closed
  and `presence.cmd start` running, the log shows no pipe at all, so step 1 reads the pipe list directly.
- `presence.cmd pretend` cannot run while `presence.cmd start` is running: the single-instance mutex refuses the
  second bridge (exit 3, `bridge: already running`). Each step says which one to use.

| # | Do | Look at | Write into EVIDENCE (gate) |
|---|---|---|---|
| 1 | Start Discord, game closed. Run `[IO.Directory]::GetFiles('\\.\pipe\') -match 'discord-ipc'` in PowerShell. | Which `discord-ipc-N` names exist. If you run PTB or Canary too, note which index belongs to which client. | The pipe names listed. Answers the open question "which pipe index with several clients". |
| 2 | `presence.cmd stop` (make sure no bridge runs), then `presence.cmd pretend` with `config.json` as shipped (`profile: "official"`, id `1445160676522856458`). Watch for 60 s. | `logs\bridge.log`: a line `connected to \\.\pipe\discord-ipc-N; handshake ok` **or** `handshake failed …`, then `SET_ACTIVITY acked` **or** an `ERROR frame (verbatim)` line. Discord: does any card appear on your profile, and which fields (name, "Story Mode", timer, image)? | E1 (official half) and G3: the log lines verbatim, and the fields you actually saw, or "no card". |
| 3 | `presence.cmd start`, then open the game. Wait at least 30 s. | Log: `game window: hwnd=… class=… pid=…`, `SET_ACTIVITY acked`. If instead you see `-- near miss` in `presence.cmd probe` or an `unlisted class` warning in the log, the build uses a new class. Discord: card, image, and the timer. Compare the timer with how long the game has been open, not with when you ran `start`. | G2 (pipe + handshake lines) and the "real window" half of G4: log lines, the timer value next to the game's real run time, and the class name if it was new. |
| 4 | Close the game, bridge still running. | Log: `game window gone; clearing the card`, `activity cleared`. Discord: time until the card disappears (one poll is 2 s). | G4 (clear half): the log lines and the time until the card cleared. |
| 5 | Create your own app in the Discord developer portal, upload art under the key `gta6`, put its Application ID in `config.json` with `"profile": "own"` and `"large_image": "gta6"`, then `presence.cmd stop` and `presence.cmd pretend`. | Log: `acked`, or an `ERROR frame` naming the asset followed by `retrying once without the assets block`. Discord: is the title your app's name or `Grand Theft Auto VI` (the `name` override)? Is your uploaded image shown? | E1 (own half): which name rendered, whether the art rendered, any ERROR frame verbatim. |
| 6 | With a card showing (step 3 setup), run `presence.cmd stop`, then `tasklist /FI "IMAGENAME eq pythonw.exe"`. | `stop` output and exit code; the card disappearing; tasklist printing no `pythonw.exe`. | G5: the stop output, whether the card cleared, the tasklist line. |

If a step fails, stop there and record it; later steps depend on the earlier ones working. Discord restart
recovery (pull Discord down mid-run, check the log reconnects and re-sends) is not on this list and stays
unverified.

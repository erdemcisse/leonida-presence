# Evidence log

Two kinds of rows: what was **verified** (with the method), and what is **still pending a live run**. Nothing in
the pending section may be reported as a result until it is filled in with an observation.

Rows 1–8 were collected from the public Discord API and the local runtime binaries. Rows 9–17 were measured on
this PC on 2026-12-08 with the 4.0.4 runtime running (PID 25072) and the Discord desktop client **not** running;
each row names the exact command, so every one of them can be re-run.

## Verified — 2026-12-08

| # | Claim | Method | Result |
|---|---|---|---|
| 1 | Discord's database cannot detect this title | `GET https://discord.com/api/v10/applications/detectable`, searched for the entry | entry `1445160676522856458` *Grand Theft Auto VI* has `executables: []` |
| 2 | The Discord overlay cannot attach to this title | same payload + field documentation for the detectable object | `overlay: false`, `overlay_methods: null`, `hook: true` |
| 3 | Discord's own cover art is not reachable | `GET https://cdn.discordapp.com/app-assets/1445160676522856458/<cover hash>.png?size=1024`, and the icon hash | both **HTTP 404** ⇒ `official` profile shows no art |
| 4 | A local process can set the card over IPC | protocol documentation for the IPC pipe and `SET_ACTIVITY`; field limits (details/state 2–128 chars, ≤2 buttons, asset keys lower-cased) | framing: opcode 0 handshake `{v:1,client_id}`, opcode 1 frames `{cmd,args,nonce}` |
| 5 | `name` on the activity overrides the displayed application name | activity field documentation | documented as supported ⇒ basis of the `own` profile |
| 6 | ~~The runtime windows are identifiable by class name `larp`~~ **retracted** | UTF-16 scan of the local runtime binaries | the scan found the *string*, not a registered window class — see **Retraction** below |
| 7 | The window title is the game caption plus a stats suffix | source of the GPU host: `SetWindowTextW` with the `\| larp <fps> fps …` format | ⇒ title matching is unreliable, class matching is used |
| 8 | The launcher carries the same class name | same scan on `larp-launcher.exe` | present ⇒ must be excluded via `exe_deny` |

### Local runs

| # | Claim | Method | Result |
|---|---|---|---|
| 9 | The running runtime's window is class `sgaWindowClass`, not `larp` | `python detect.py --probe` | exit 0, 23 lines, exactly one `sgaWindowClass` row: `395746 \| sgaWindowClass \| 25072 \| C:\Users\CISSE\Downloads\GTA.6\larp-gimzzy-4.0.4\bin\larp.exe \| 2560x1439 \| Americas \| larp 18 fps 56.4 ms/frame 7997 draws/frame`; **zero** rows with class `larp` |
| 10 | The matcher selects that window and ignores everything else on screen | `python bridge.py --probe` | exit 0; `-- 22 visible window(s)`; `-- selected: hwnd=395746 class='sgaWindowClass' pid=25072 exe="larp.exe" 2560x1439` |
| 11 | No live card can be verified on this machine | `tasklist /FI "IMAGENAME eq Discord.exe" /NH` | `INFO: No tasks are running which match the specified criteria.` (`larp.exe 25072` is running) |
| 12 | The per-user mutex can be created without elevation | `CreateMutexW(NULL, FALSE, "Global\gta6-presence-bridge")` | non-NULL handle, `GetLastError() == 0` (no `ERROR_ALREADY_EXISTS`) |
| 13 | The `own` payload is byte-for-byte the documented one, and the exit frame clears it | `python bridge.py --config <own-profile.json> --dry-run --pretend-running --once` | `{"cmd": "SET_ACTIVITY", "args": {"pid": 25072, "activity": {"type": 0, "name": "Grand Theft Auto VI", "details": "Story Mode", "timestamps": {"start": 1796693229288}, "assets": {"large_image": "gta6", "large_text": "Grand Theft Auto VI"}, "status_display_type": 0}}, "nonce": "4358a4be-…"}` then `{"cmd": "SET_ACTIVITY", "args": {"pid": 25072, "activity": null}, "nonce": "507a9117-…"}` |
| 14 | The whole repo compiles and the suite is green | `python -m compileall -q .`; `python -m unittest discover -s tests -v` | exit 0, `COMPILE_EXIT=0`; exit 0, `Ran 63 tests … OK`, no skips (test_detect 17, test_bridge 24, test_rpc 22) |
| 15 | Start hides, detects, retries, and stop is clean | `presence.cmd start` → 4 s → `python bridge.py --stop` | `presence.cmd start` printed `presence: started in the background (no console window).`; hidden `pythonw.exe` PID 25900; log `game window: hwnd=395746 class='sgaWindowClass' pid=25072 …`, then `Discord pipe unavailable (… tried 10: \\.\pipe\discord-ipc-0 … -9); next attempt in 2 s`, then `in 4 s`; `--stop` exit 0 in **0.35 s**, `bridge: stopped (no activity had been set)`; `tasklist pythonw.exe` → no tasks |
| 16 | The Startup shortcut points at pythonw and the bridge | `presence.cmd autostart on` → inspect the .lnk → `presence.cmd autostart off` | target `…\Python313\pythonw.exe` (exists), args `"…\presence\bridge.py"`, working dir `…\presence\`, window style 7; `off` deletes it (`Test-Path` → `False`) |
| 17 | `timestamps.start` is the game process start, not the bridge start | `detect.process_creation_ms(25072)` vs the payload of row 13 | both `1796693229288` (= 2026-12-08 02:27:09 local, when `larp.exe` started) |
| 19 | A broken config fails loudly instead of starting nothing | `{"rpc": 5}` in `config.json`, then `presence.cmd start`; then `python bridge.py --once` | `presence: start failed - no bridge process came up.` exit **1**; foreground exit **2** with `config error: rpc must be a JSON object` |
| 20 | A raising poll is logged, not fatal | `min_width: "wide"`, `python bridge.py --config … --once` | exit **1**; the log carries `ERROR poll failed; retrying after the reconnect delay` plus the full traceback ending `ValueError: invalid literal for int() with base 10: 'wide'`; in daemon mode the loop continues (unit test `test_a_failing_poll_is_logged_and_the_loop_continues`) |
| 18 | A second bridge refuses instead of double-posting | bridge started hidden (`pythonw.exe` 28212), then `python bridge.py --dry-run --pretend-running --once` | exit **3**, stderr `bridge: already running (mutex Global\gta6-presence-bridge)`, log `second instance refused: mutex … is held`; `presence.cmd stop` then left no `pythonw.exe` |

## Retraction — row 6

The original claim was: *"The runtime windows are identifiable by class name — a UTF-16 scan of the executables
in the local runtime trees found `larp` in 23 executables, across forks and renamed builds."*

That scan proves a **string exists in a binary**; it says nothing about a registered window class. Measured
2026-12-08:

- the running runtime (`larp-gimzzy-4.0.4\bin\larp.exe`, PID 25072) owns exactly one top-level window, and its
  class is `sgaWindowClass` (row 9);
- a scan of **all** top-level windows on the desktop found **0** windows of class `larp`;
- re-scanning that same `larp.exe` for `sgaWindowClass` gives **0** hits (UTF-16 and ASCII) ⇒ the class name is
  built at run time, not compiled in.

Consequences, all applied in this repo:

- `detection.window_class` accepts one name **or a list**; the shipped default is `["larp", "sgaWindowClass"]`, and
  a window matches when its class equals any entry. Class matching is still ANDed with `exe_allow`/`exe_deny`,
  so the extra name cannot admit a foreign process.
- `docs/DESIGN.md` §4's "the class is compiled in, so it survives forks" is **unsupported**; a fork's class name
  must come from `presence.cmd probe`, not from a string scan.
- The "23 executables" figure stays true only as a string count. It is no longer evidence for anything.

## Pending — live gates

Run on a machine with the Discord desktop client running. Fill the last column with what was actually observed;
a gate that was not run stays empty.

| Gate | Scenario | Expected observation | Recorded |
|---|---|---|---|
| E1 | `--pretend-running` with `profile: "own"`, then `profile: "official"` | which of the two renders a card, and whether the `name` override is respected | **not run** — `Discord.exe` absent (row 11) and no user-created app id exists on this machine; only Discord's own `1445160676522856458` is configured. Both payload shapes are verified on the dry-run client (row 13); *which* one renders needs the client. |
| G1 | `python bridge.py --help`, `--probe`, import of every module | no traceback; `--probe` lists windows with class, pid, exe | **passed** — `--probe` exit 0 with the row of row 9; `compileall` and test discovery import `detect`, `rpc`, `bridge` with no traceback (row 14) |
| G2 | bridge started with Discord open | log names the pipe it found and the handshake acknowledgement | **not run** — no client. The failure path is recorded instead: the log names all ten pipes and backs off 2 s → 4 s (row 15) |
| G3 | `--pretend-running` for 60 s | a card appears for the viewer (`name` redacted) | **not run** — no client |
| G4 | real game window opened, then closed | card appears while the window exists, clears within one poll after it closes | **half** — detection and the process-start timestamp are verified live (rows 9, 10, 15, 17); the exit frame `activity: null` is verified on the dry-run client (row 13); card visibility is unobservable without a client |
| G5 | `presence.cmd stop` while the card is up | card clears; no orphaned process | **half** — `--stop` returns in 0.35 s and leaves no `pythonw.exe` (row 15); "the card clears" needs a card, which needs a client |

## Open questions

- Which pipe index is used when more than one Discord client is installed (stable / PTB / Canary)?
- Does `profile: "official"` render anything at all for an application the client knows but did not create?
- Does the `name` override survive a Discord client update?
- Can `profile: "own"` use Discord's own id `1445160676522856458` (with no uploaded art) to get the name override,
  or does Discord reject an id the user does not own?
- Is `sgaWindowClass` stable across runtime builds, or does it change per fork? Only 4.0.4 has been measured.

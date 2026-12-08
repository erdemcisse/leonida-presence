# Evidence log

Two kinds of rows: what was **verified** (with the method), and what is **still pending a live run**. Nothing in
the pending section may be reported as a result until it is filled in with an observation.

Rows 1–8 were collected from the public Discord API and the local runtime binaries. Rows 9–17 were measured on
this PC on 2026-12-08 with the 4.0.4 runtime running (PID 25072) and the Discord desktop client **not** running;
each row names the exact command, so every one of them can be re-run.

Rows 30–34 (2026-12-08, afternoon) were measured with the Discord desktop client **running** and a game live —
the first rows where a real client answered. Absolute paths in this log are genericised (`<install>`, `<repo>`) so
the file can be published; the runs used the author's own directories.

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
| 9 | The running runtime's window is class `sgaWindowClass`, not `larp` | `python detect.py --probe` | exit 0, 23 lines, exactly one `sgaWindowClass` row: `395746 \| sgaWindowClass \| 25072 \| <install>\larp-gimzzy-4.0.4\bin\larp.exe \| 2560x1439 \| Americas \| larp 18 fps 56.4 ms/frame 7997 draws/frame`; **zero** rows with class `larp` |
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

### Phase 2 runs — 2026-12-08 (after commits `47dd8ad`, `ded40d5`, `4917ca2`)

Game closed, Discord not running. Row 14's count (63) was correct when recorded; the suite had grown to 69 by the
handover and is 90 now. Rows 1–20 are unchanged.

| # | Claim | Method | Result |
|---|---|---|---|
| 21 | The tree compiles and the suite is green with no skips | `python -m compileall -q .`; `python -m unittest discover -s tests` | `COMPILE_EXIT=0`; `Ran 90 tests … OK`, exit 0; `-v` output has 0 lines ending `skipped`/`FAIL`/`ERROR` (test_rpc 24, test_detect 19, test_bridge 47) |
| 22 | The dry run prints a set frame then a clear frame, and `config.json` (`profile: official`) wins over the code default | `python bridge.py --dry-run --pretend-running --once` | exit 0; `{"cmd": "SET_ACTIVITY", "args": {"pid": 26000, "activity": {"type": 0, "details": "Story Mode", "timestamps": {"start": 1796695628993}, "status_display_type": 0}}, "nonce": "f7f94c78-…"}` then `{"cmd": "SET_ACTIVITY", "args": {"pid": 26000, "activity": null}, "nonce": "2eeff09e-…"}`; log `profile=official`; no `name`/`assets` (official profile) |
| 23 | With the game closed, nothing is selected | `python bridge.py --probe` | exit 0; `-- 21 visible window(s)`, `-- no window matches the detection config` |
| 24 | `--status` after a dry run claims no handshake and no game | `python bridge.py --status` | exit 0; `bridge: not running (pid 26000, …)`, `handshake: dry-run`, `game: none detected` (before the fix it printed `handshake: ok` and the pretend window) |
| 25 | Start, a second start, status and stop behave and leave nothing behind | `.\presence.cmd start` ×2, `status`, `stop`, then `tasklist /FI "IMAGENAME eq pythonw.exe" /NH` | first start exit 0 `presence: started in the background …`; second start exit 0 `presence: already running.` (no second process); status `bridge: running (pid 21992, …)`, `game: none detected`; stop exit 0 in 0.4 s `bridge: stopped (no activity had been set)`; tasklist `No tasks are running …`; status after `bridge: not running (pid 21992, …)` |
| 26 | `stop` cannot kill a process that reused the bridge's pid | unit tests `test_stop_never_kills_a_reused_pid`, `test_status_reports_a_reused_pid_as_stale`, `test_old_state_without_creation_time_is_stale`, `test_stop_kills_only_the_recorded_bridge` (real child process) | pass (row 21). Before the fix `cmd_stop` checked only that *some* process held the pid |
| 27 | Keepalive, retry-once after an asset rejection, backoff after any other rejection, re-`SET` after reconnect, stable timer with an unknown start time | `SendTests` in `tests/test_bridge.py` (fake clock, recording client) | pass (row 21). This proves the bridge's schedule and frames, **not** that Discord accepts them |
| 28 | The Startup shortcut still points here | read the `.lnk` with `WScript.Shell` | `…\Python313\pythonw.exe | "<repo>\bridge.py" | <repo>\` (unchanged; not touched by tests) |
| 30 | The bridge finds the real client's pipe and completes the handshake | `python bridge.py --status` with Discord running (6 `Discord.exe` processes); `[IO.Directory]::GetFiles('\\.\pipe\') -match 'discord-ipc'` | pipe list = exactly `\\.\pipe\discord-ipc-0`; status `pipe: \\.\pipe\discord-ipc-0 (index 0)`, `handshake: ok`, `last error: none` |
| 31 | The card is re-sent on the keepalive cadence, not on every poll | timestamps of `SET_ACTIVITY acked` in `logs\bridge.log` | `12:55:58,790` then `12:56:14,909` (nonce `6b075f8d`) = **16.1 s** = the 15 s keepalive plus up to one 2 s poll; acks continue every ~16 s |
| 32 | Closing the game window clears the card | `logs\bridge.log`, game closed ≈12:49:57 | `12:49:57,066 no game window matched; 296 windows scanned, rejections {'class': 296}` → `12:49:57,067 game window gone; clearing the card` → `12:49:57,088 activity cleared (activity: null, pid=12720)` = **21 ms** |
| 33 | A newly started game is picked up and the card re-set | `logs\bridge.log`, second launch | `12:51:57,468 game window: hwnd=3278880 class='sgaWindowClass' pid=7036 exe="larp.exe" 2474x1392` → `12:51:57,500 SET_ACTIVITY acked (pid=7036)`; previous game pid 12720; timer follows the new process start `2026-12-08T12:51:52.643` (278 s elapsed at 12:56:31) |
| 34 | The card actually renders | the owner's report after the live run above | owner: **"okay it works."** (2026-12-08 12:57), `profile: "official"`, Discord's own id `1445160676522856458`. Field level (timer digits, empty art area) was not itemised by the owner; this row records the card appearing, not a screenshot |
| 29 | `--probe` with the near-miss section (commit `2a0c2cd`) on this desktop, game closed | `python bridge.py --probe`; `python detect.py --probe` | exit 0; 21 window rows (titles not copied here: they name private browser tabs), then `-- 21 visible window(s)`, `-- no window matches the detection config`, and **no** `-- near miss` line (no `larp*.exe` is running); `detect.py --probe` exit 0, `-- 21 window(s)`. The near-miss lines themselves are proven only by `ProbeNearMissTests` (synthetic windows), not on a real new build. That section was renamed `-- exe-only match` on 2026-12-08 when matching became class **or** exe (row 35); this row stands as recorded |
| 35 | Fork builds ship different executable names | file inventory of the runtime trees on disk (no build launched) | `larp\bin\larp.exe`; `larpcity-1.2.4\bin\larp.exe`; `larp-gimzzy\bin\larp.exe` plus `larp-g1.exe`, `larp-g1b.exe`…`larp-g1l.exe`, `larp-fatlto.exe`, `larp-merged.exe`, `larp-nerr.exe`, `larp-new.exe`; `oceandrive-0.9.17\OceanDrive.exe` and `oceandrive-0.9.17\victory.exe`; `Game\victory.exe`; `Game\game_scarlett_master.exe` ⇒ `exe_allow: ["larp*.exe"]` alone cannot cover the family, and this is why matching became class **or** exe |
| 36 | A non-`larp*.exe` binary is selected on the class signal alone | 45 s ctypes fixture window: `RegisterClassW("sgaWindowClass")`, 1280×720, visible, owning process `python.exe`; `python bridge.py --probe` while it was up; process then killed | exit 0, `-- 18 visible window(s)`, `-- selected (class): hwnd=21890788 class='sgaWindowClass' pid=21536 exe="python.exe" 1280x720 title=''` ⇒ the renamed-fork case works without a config edit. A desktop fixture, not a game build |
| 37 | A title-hint false positive, found and fixed before shipping | `python bridge.py --probe`, game closed, hint `(?i)\b(americas|grand theft auto|gta)\b` | `-- unmatched game-like window: class 'Chrome_WidgetWin_1' exe=<another desktop app> 1717x1029 hwnd=263856 title='<a window title containing "GTA">'` — a browser window matched on the bare word `GTA`. Hint narrowed to `(?i)\b(americas|grand theft auto)\b`; re-run exit 0, `-- 17 visible window(s)`, `-- no window matches the detection config`, no hint line |
| 38 | The class-or-exe change keeps the protocol and the payload identical | `python -m compileall -q .`; `python -m unittest discover -s tests`; `python bridge.py --dry-run --pretend-running --once`; `python bridge.py --status` | compileall exit 0; `Ran 103 tests … OK` (was 96: 7 new, 2 rewritten for the new reasons); dry run exit 0, two frames — `SET_ACTIVITY` with `{"type":0,"details":"Story Mode","timestamps":{…},"status_display_type":0}` then `activity: null`; `--status` read the daemon that was running at the time |
| 39 | The packaged exe behaves like the source build | `python -m PyInstaller --noconfirm --clean --onefile --name GTA6Presence bridge.py` (PyInstaller 6.22.3, Python 3.13), then `GTA6Presence.exe --probe`, `--dry-run --pretend-running --once`, `presence.cmd start` → `status` → second instance → `stop`, and `presence.cmd autostart on` → read the `.lnk` → `off` | build exit 0, `dist\GTA6Presence.exe` **8,092,572 bytes**; `--probe` exit 0, `-- 16 visible window(s)`, `-- no window matches the detection config` (game and Discord closed); dry run exit 0, `{"type": 0, "details": "Story Mode", "timestamps": {"start": 1796732357065}, "status_display_type": 0}` then `activity: null` — no `name`, no `assets`, i.e. `official` with **no config.json next to the exe**; `presence.cmd start` exit 0 launched `GTA6Presence.exe` (bootloader 22408 + child 10316, no `pythonw.exe`), `status` `bridge: running (pid 10316, started 2026-12-08T13:19:22)`, a second instance exit **3** with `bridge: already running (mutex Global\gta6-presence-bridge)`, `stop` exit 0 `bridge: stopped (no activity had been set)` and no `GTA6Presence.exe` left; `Start.cmd` → exit 0 with `GTA6Presence.exe` 7636 + 22052 and `Stop.cmd` → exit 0 with `tasklist` reporting none, both double-click wrappers working unchanged; autostart `.lnk` resolved `TARGET=<repo>\GTA6Presence.exe`, `ARGS=` (empty), `WD=<repo>\`, `WIN=7`. Built and run on this machine only: `.github/workflows/release.yml` has never executed (no remote), and no card was shown in this row — the client was closed |

| 40 | A real client accepts the presence and keeps it alive | `cmd /c Start.cmd`, Discord desktop running, game started through `<install>\bin\launch.ps1 -Resolution 2560x1440`; `logs\bridge.log`, `logs\state.json`, `GTA6Presence.exe --status` | `15:37:42.742 bridge starting: pid=18308 profile=official`; `15:39:19.109 connected to \\.\pipe\discord-ipc-0; handshake ok (user <redacted>)`; `SET_ACTIVITY acked` at `15:39:19.121`, `15:39:35.234`, `15:39:51.384`, `15:40:07.548`, `15:40:23.679`, `15:40:39.772`, `15:40:55.979`, `15:41:12.130`, `15:41:28.239` — gaps **16.10 / 16.15 / 16.16 / 16.13 / 16.09 / 16.21 / 16.15 / 16.11 s**, i.e. the 15 s keepalive plus up to one 2 s poll; `--status` `pipe: \\.\pipe\discord-ipc-0 (index 0)`, `handshake: ok`, `last error: none`. Starting `larp.exe` directly exits with code 2 — this package has to be launched through `bin\launch.ps1` |
| 41 | Detection reaches the client in 44 ms, and the window is measured at full size | same run; `--probe`; `logs\state.json` | `15:39:19.077 game window: hwnd=526758 class='sgaWindowClass' pid=28144 exe="larp.exe" 2474x1392 title='Americas'` → `15:39:19.121 SET_ACTIVITY acked (pid=28144, nonce=77cad3c1)` = **44 ms**; the window reads `2474x1392` at first sight and `2560x1440` in the later `--probe` and `state.json` — full pixels on a 2560-wide desktop, so the DPI call is in effect (before it, a 200 % display reported 1280x720) |
| 42 | The card renders — name, details, timer — and the art is the client's own | owner screenshot of their own Discord profile, 2026-12-08 15:41, taken during row 40; the card crop is committed as `docs/card.png` | `Playing` → **Grand Theft Auto VI**, `Story Mode`, a running `1:43` timer, and a GTA VI cover image. `profile: official` sends neither `name` nor `assets`, so the text comes from the client's record for `1445160676522856458`, and the artwork is drawn from that same record (read as the most likely cause of this observation, not from a payload field). This answers the `does official render at all` question below and corrects an earlier claim: with no `assets` the card is **not** blank |
| 43 | Stopping the bridge clears the card; a restart re-establishes it | `cmd /c presence.cmd stop` with the card up, then `cmd /c Start.cmd` | stop exit 0 printing `bridge: stop requested (pid 18308)` and `bridge: stopped, card cleared`; log `15:41:31,503 activity cleared (activity: null, pid=28144)` then `15:41:31,513 bridge stopped` (**10 ms**); restart exit 0, `--status` `bridge: running (pid 28336, started 2026-12-08T15:41:38)`, `handshake: ok`, `last ack: 2026-12-08T15:41:38 nonce=aacad997`, the same `game: hwnd=526758 pid=28144` still tracked |
| 44 | The release workflow builds and publishes the exe | `git push origin v0.1` on `erdemcisse/leonida-presence`; `gh run watch 48085819116`; `gh release view v0.1`; then `gh release download v0.1 -p GTA6Presence.exe` and run the download | run `48085819116`, job `windows-exe: success`; release assets `GTA6Presence.exe` **9,527,991 bytes**, `Start.cmd` 344, `Stop.cmd` 329; the downloaded exe (`sha256 baea711b…`) ran `--probe` exit 0 (`-- 20 visible window(s)`, `-- no window matches the detection config` with the game closed) and `--status` exit 0 (`bridge: never ran (no <its own folder>\logs\state.json)`, i.e. it resolves its data next to itself like the source build) |
| 45 | The card clears when the owner closes the game — second run, later build | `logs/bridge.log` around 15:43; `GTA6Presence.exe --status` afterwards | acks through `15:43:47,665 (nonce=dbd4cb02)`; `15:43:55,696 no game window matched; 335 windows scanned, rejections {'not_visible': 315, 'too_small': 14, 'class_and_exe': 6}`; `15:43:55,697 game window gone; clearing the card`; `15:43:55,718 activity cleared (activity: null, pid=28144)` = **21 ms**; `--status` then `game: none detected` while `pipe` and `handshake` stay recorded. The owner had closed the game himself; nothing was killed |
## Accepted risk — 2026-12-08

| Item | Why it stays open | What limits it |
|---|---|---|
| Client acceptance of the `own` profile and of the `name` override (E1, G3) | only Discord's own application id exists on this machine, so no user-created app can be exercised | `official` frames are accepted by a real client (rows 30–34); the `own` payload shape is proven only on the dry-run client (row 13) |
| `detection.window_class` measured on build 4.0.4 only | no other runtime build was launched | matching is class **or** exe (row 35), so either signal suffices; a window that matches neither but carries a game title is named by `--probe` (`detect.game_like_unmatched`, `test_unmatched_game_like_window_is_logged_once`) |
| OR-matching widens what can count as the game | a fork launcher that registers class `larp`/`sgaWindowClass` under a name not in `exe_deny` would now match by class | `exe_deny` wins over both signals and covers `larp-launcher.exe`, `*-launcher.exe`, `launcher*.exe`; the launcher shipped with the measured build is rejected (row 10) |
| The exact wording of Discord's asset `ERROR` | never observed from a real client | `mentions_asset` matches `asset`/`image` only; an unmatched asset error is backed off and logged verbatim, not looped |
| `presence.cmd start` waits ~3 s before checking | a bridge that dies after the check is reported as started | the death is in `logs\bridge.log`; `status` then says `not running` |
| The released exe is unsigned and built with PyInstaller `--onefile` | Windows SmartScreen warns on first run, and heuristic AV engines sometimes flag a fresh unsigned onefile | the source is in the repo and `build-exe.cmd` reproduces the binary; the exe still starts only the bridge (no game touch, no network), and `dist\` is never committed |
| The `release` workflow has never run | this repo has no remote yet | the same build and smoke test were run locally (row 39); the workflow is a convenience for tagging, not a claim |

_Another desktop window's title in row 37 was redacted on 2026-12-08 before
publication; the observations themselves are unchanged._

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

- `detection.window_class` accepts one name **or a list**; the shipped default is `["larp", "sgaWindowClass"]`.
- **Matching changed on 2026-12-08 to class OR exe** (row 35): a window counts when either signal matches, with
  `exe_deny` checked first. Requiring both was the stricter reading, but forks rename the binary
  (`larp.exe` / `victory.exe` / `OceanDrive.exe`), so the conjunction left legitimate builds with no card.
  The consequence is stated as an accepted risk below.
- `docs/DESIGN.md` §4's "the class is compiled in, so it survives forks" is **unsupported**; a fork's class name
  must come from `presence.cmd probe`, not from a string scan.
- The "23 executables" figure stays true only as a string count. It is no longer evidence for anything.

## Pending — live gates

Run on a machine with the Discord desktop client running. Fill the last column with what was actually observed;
a gate that was not run stays empty.

| Gate | Scenario | Expected observation | Recorded |
|---|---|---|---|
| E1 | `--pretend-running` with `profile: "own"`, then `profile: "official"` | which of the two renders a card, and whether the `name` override is respected | **half** — `profile: "official"` renders, name and cover art included (rows 34, 42). `profile: "own"` was not run (no user-created app id on this machine), so the `name` override and the uploaded-art path stay unmeasured |
| G1 (here: imports/probe — **not** the BRIEF's G1, which is the card's identity and is E1 above, not run) | `python bridge.py --help`, `--probe`, import of every module | no traceback; `--probe` lists windows with class, pid, exe | **passed** — `--probe` exit 0 with the row of row 9; `compileall` and test discovery import `detect`, `rpc`, `bridge` with no traceback (row 14) |
| G2 | bridge started with Discord open | log names the pipe it found and the handshake acknowledgement | **passed** — `\.\pipe\discord-ipc-0` found, `handshake: ok`, acks carry echoed nonces (rows 30–31). The no-client failure path is also recorded: it names all ten pipes and backs off 2 s → 4 s (row 15) |
| G3 | `--pretend-running` for 60 s | a card appears for the viewer (`name` redacted) | **not run** — the live run used the real window path (rows 32–34), not `--pretend-running`; the 60 s pretend card is still its own scenario |
| G4 | real game window opened, then closed | card appears while the window exists, clears within one poll after it closes | **passed** — window appeared → `SET_ACTIVITY` acked 32 ms later (row 33) and 44 ms later in the 15:39 run (row 41); window gone → `activity: null` 21 ms later (row 32), and again 21 ms later on a second live run (row 45); the card was on the profile while it ran (row 34, reported; row 42, photographed) |
| G5 | `presence.cmd stop` while the card is up | card clears; no orphaned process | **passed** — `presence.cmd stop` with the card up: exit 0, `activity: null` 10 ms before the process ended, card gone, and the next `Start.cmd` put it back (row 43). No orphan: `--stop` returns in 0.35 s and leaves no `pythonw.exe` (row 15) |

## Open questions

- Which pipe index is used when more than one Discord client is installed (stable / PTB / Canary)? With one client,
  index 0 was found (row 30).
- Does `profile: "official"` render anything at all for an application the client knows but did not create?
  **Answered yes** — a card rendered, with a GTA VI cover drawn from the client's own record (rows 34, 42).
- Does the `name` override survive a Discord client update?
- Can `profile: "own"` use Discord's own id `1445160676522856458` (with no uploaded art) to get the name override,
  or does Discord reject an id the user does not own?
- Is `sgaWindowClass` stable across runtime builds, or does it change per fork? Only 4.0.4 has been measured.
  Since 2026-12-08 this is no longer load-bearing: a changed class still matches on the exe signal, and a renamed
  exe still matches on the class signal (rows 35–36).

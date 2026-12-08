# Revised plan — 2026-12-08

Baseline measured before any change: `compileall` exit 0; `unittest discover -s tests` exit 0, **69 tests, OK, no
skips**; `--probe` exit 0, `-- no window matches the detection config`; no `pythonw.exe` running.

## Done and verified vs. claimed

| Verified (command on record) | Claimed, not verified |
|---|---|
| Frame codec, handshake + `SET_ACTIVITY` bytes, PING/PONG, asset `ERROR` → `RemoteError`, reopen-after-close: fake named pipe (`test_rpc`) | DESIGN §8 "checked by hand": 15 s keepalive, retry-once after asset rejection, re-`SET` after reconnect. No row in EVIDENCE shows a hand check, and none was possible without Discord |
| Matcher table, largest wins, deny before allow (`test_detect`) | README "What you get": card, name, art, timer, "survives Discord restarts" all marked **works**. No live client ever ran (EVIDENCE row 11) |
| Dry-run set → clear, mutex, config shape (`test_bridge`); EVIDENCE rows 9–20 | EVIDENCE gate **G1 "passed"** is the import/probe check; the BRIEF's G1 is the card's identity, which never ran. Same label, two meanings |

Drift: EVIDENCE row 14 records 63 tests; today 69. Row stays; a new dated row records the new count.

## Open problems → smallest fix → test that catches it

| # | Sev | Problem | Fix | Test |
|---|---|---|---|---|
| P1 | **High** | `cmd_stop` taskkills any live process that holds the recorded pid; after a crash the pid can belong to something else. `cmd_status` (and so `presence.cmd start`) also calls that process "running", so start can print *started* with no bridge | record the bridge's own process creation time in `state.json`; "alive" = same pid **and** same creation time; taskkill only on a match | `test_stop_never_kills_a_reused_pid`, `test_status_reports_a_reused_pid_as_stale`, `test_stop_kills_only_the_recorded_bridge` (real child process) |
| P2 | Med | Keepalive and retry-once untested; a non-asset `ERROR` leaves `current_pid` unset, so the frame is re-sent every 2 s poll forever | fake clock + recording client; after a non-asset error wait one keepalive before resending | `test_keepalive_resends_at_15_s_not_before`, `test_asset_error_retries_once_without_assets`, `test_non_asset_error_waits_a_keepalive`, `test_reconnect_sends_the_activity_again` |
| P3 | Med | `mentions_asset` matches any "invalid", so an unrelated error strips the art for the rest of the run | match asset/image keys only | `test_mentions_asset_ignores_unrelated_invalid_errors` |
| P4 | Med | Unknown process start becomes `time.time()` on **every** send, so the timer resets each keepalive | remember the first-seen time per pid; log once that it is a fallback | `test_unknown_creation_time_keeps_a_stable_start` |
| P5 | Med | `--status` after a dry run says `handshake: ok`; after exit it still prints the last game | `handshake` = `dry-run` / `ok` / `none` from what happened; clear the window before the final state write | `test_status_after_dry_run_claims_no_handshake`, `test_status_after_exit_says_game_none_detected` |
| P6 | Low | State-file write failures logged at DEBUG (below INFO), so `--status` can go stale silently under `pythonw` | log at WARNING, once per error | `test_state_write_failure_is_logged` |
| P7 | Low | Item 3: the `open()` fallback cannot spin forever (every wait has a deadline), but with no Win32 handle `_peek` returns "unknown" and nothing is ever read: every handshake times out with a misleading message | remove the fallback; with no Win32 API `connect()` raises at once with the reason | `test_connect_without_win32_api_fails_fast` |
| P8 | Low | `presence.cmd start` while a bridge already runs launches a second one (refused by the mutex) and still prints *started* | check status first; print "already running" | manual run, recorded in EVIDENCE |
| P9 | Accept | Item 4: `window_class` measured on 4.0.4 only | keep the list; log once when an allowed `larp*.exe` owns a large window whose class is not listed, naming the class | `test_class_candidates_names_unlisted_classes` |

Not changing without your say-so: the code default is `profile: own` with Discord's own id (the BRIEF's default),
while `config.json` uses `official`. Whether `own` works with an id you do not own is open question E1.

## Docs (audit only, no invented observations)
README table → "verified offline / needs a live client"; DESIGN §8 "checked by hand" → the new test names;
EVIDENCE: append rows for every command run in phase 2, rename the gate table's G1 to avoid the BRIEF clash
(both meanings stay visible), record P9 and the unverifiable live gates as accepted risk. Nothing deleted.

## Work split (disjoint files, one owner each)

| Package | Files | Items | Runs |
|---|---|---|---|
| A transport | `rpc.py`, `tests/test_rpc.py` | P3, P7 | parallel |
| B detection | `detect.py`, `tests/test_detect.py` | P9 helper | parallel |
| C lifecycle | `bridge.py`, `presence.cmd`, `tests/test_bridge.py` | P1, P2, P4, P5, P6, P8 | parallel; wires B's helper after B lands |
| D docs | `README.md`, `docs/DESIGN.md`, `docs/EVIDENCE.md` | audit findings | drafted in parallel, filled by the integrator with real output |

Integrator (me): merge, `compileall`, full suite, the five verification commands, CRLF check on `.cmd`/`.vbs`,
no `pythonw.exe` left, Startup shortcut unchanged, one small commit per package on `main`. Tests use temp paths
and a test-scoped mutex; none touch `logs\`, `state.json` or the Startup folder.

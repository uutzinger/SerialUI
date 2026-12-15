# Changelog

All notable changes to SerialUI are documented here.

## 1.5.10 - 2026-12-15

### Fixed

- Keep Serial Input and Send File enabled while either USB/Serial or BLE remains connected and disable them when the last connection closes.
- Prevent BLE device selection and receiver start/stop changes from overriding the shared transmit controls.
- Block duplicate BLE scans and connection attempts. Restore Connect after a failed attempt and retain Disconnect when a disconnection fails and the link stays open.
- Combine active scan reports so devices qualify by the Nordic UART Service UUID and pick up their advertised name when it arrives. Scan for six seconds on demand and extend the two-second first-open scan when no matching device appears.
- Retry transient BLE connection failures once within the same timeout budget. Prefer the selected address and require a unique advertised name and service match if the address changes.
- Report GATT setup, MTU setup, and notification subscription separately. Continue with the default MTU when negotiation fails and the connection stays open.

### Validation

- Pass 44 tests headlessly, including shared transmit controls, BLE scan and connection recovery, and release publication.
- Live USB/BLE hardware validation remains pending.

## 1.5.9 - 2026-11-02

### Fixed

- Re-enable BLE Scan after failed or cancelled scans so Bluetooth can be turned on and scanning retried without restarting SerialUI.
- Log Bluetooth scan failures with adapter and retry guidance plus the underlying error.
- Explicitly select CRLF for both Serial and BLE at startup, including the UI form defaults, matching Arduino `Serial.println()`.
- Correct the Help dialog description to identify its instructions source.

### Validation

- Pass 16 focused receiver lifecycle, BLE scan recovery, and command-framing tests, Python compilation checks, and `git diff --check`.
- Verify both line-ending selectors default to CRLF with an offscreen UI check.
- Live Bluetooth adapter recovery and packaged application testing remain pending.

## 1.5.8 - 2026-08-16

### Fixed

- Prevent duplicate BLE notification subscriptions by guarding asynchronous start and stop transitions and ignoring stale completions from earlier connections.
- Restore BLE notifications through the same guarded path after reconnect instead of calling `start_notify()` directly.
- Start and stop Serial/BLE receivers only when aggregate Terminal or Plotter demand changes, without retriggering reception for every command or repeated ready event.
- Keep Terminal and Plotter as independent consumers of one received stream using unique Qt signal connections.
- Preserve one synchronous `readyRead` connection when Serial receiver start requests are repeated.

### Added

- Add focused regression tests for overlapping BLE lifecycle requests, reconnects, repeated ready events, Terminal/Plotter fan-out, aggregate receiver demand, and repeated Serial starts.

### Validation

- Pass 13 focused lifecycle and command-framing tests, Python compilation checks, and `git diff --check`.
- Live MAX30001G BLE hardware validation remains pending.

## 1.5.7 - 2026-08-01

### Fixed

- Route command text and file sends only to checked, connected Serial and BLE sources.
- Preserve each selected transport's configured end-of-line bytes exactly, including CR, LF, CRLF, LFCR, and no terminator.
- Keep MAX30001G line-oriented commands such as `.` and `z` usable over BLE by appending the expected final terminator.
- Keep recording state synchronized with the checked Serial and BLE display sources.

### Added

- Add focused command-payload tests for line endings, multiline commands, trailing newlines, and empty input.
- Document release changes in this changelog so release notes can be generated from the matching version section.

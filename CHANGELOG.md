# Changelog

Notable changes to droidtape are recorded here. The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project follows [Semantic Versioning](https://semver.org/).

Changes to the recording format and the Task Spec schema are versioned separately and must be called out explicitly.

## [Unreleased]

### Added

- Software Requirements Specification, open questions, and ADR-0001 (project name).
- README, contribution guide, code of conduct, and security policy.
- DCO sign-off check on pull requests.
- Tests and lint on pull requests, without a device.
- Changelog, issue templates, and pull request template.
- Requirements for step boundaries (FR-REC-010) and action equivalence (FR-RPL-011).
- Delivery order for v0.1, v0.2, and v1.0, and first device latency measurements.
- MCP server (`droidtape serve`) that lets an agent see and operate one Android device and records each run.
- Actions wait for the screen to settle and report whether it changed (FR-DEV-010).
- The status bar and notification pop-ups are hidden from agents and recordings by default.
- Actions sent together run in the order they were sent, and element refs are never reused.
- Actions return the elements now on screen, so agents need fewer separate looks.
- Taps on an element that has moved or changed since the agent last looked are refused.
- The on-device helper is reachable only from the device itself and needs a per-session key.
- `serve --allow-app` limits which apps an agent can see and use (part of FR-DEV-008).
- After a disconnect, the next recording keeps the task and links to the one that was cut short.
- `droidtape view`, a local web viewer for recordings.
- `droidtape compare`, which says whether a group of runs is better or worse than another, or that it cannot tell (FR-RPL-009, and part of FR-TST-010).
- `compare` counts failed actions, cleared entries, and repeated work, and lists where they happened.
- `compare` also reports agents stuck on one screen, text that changed without an agent action, and expected text that was on screen from the start.
- `droidtape view` marks steps worth a look and shows the screens before and after them side by side, with what the agent had seen.
- `droidtape devices`, `runs`, and `show` commands.
- The on-screen keyboard is hidden from agents and recordings, because its suggestions can reveal personal words.
- Runs are closed properly when the agent's program stops droidtape with a signal, so `compare` counts them.
- ADR-0002 (Python) and ADR-0004 (device access).
- Type checks, formatting checks, package builds, security scanning, and dependency updates on GitHub.
- Support and governance documents.

### Fixed

- A failed attempt to read the screen no longer makes the agent's next action fail with an internal error.
- Pop-ups and blocked apps that appear while a screenshot is being taken no longer end up in it.
- With `--allow-app`, a screen whose UI tree cannot be read is hidden, since a blocked app could be on it.
- Queued taps no longer carry over to a different dialog or page with the same button in the same place.
- Typing never installs or switches to another keyboard app.
- `compare --expect-text` no longer fails runs that end on the home screen or without `end_run`.

### Changed

- Action Replay and Fork are deferred and no longer required for v1.0.
- Proposed minimum Android version lowered from 10 (API 29) to 9 (API 28).

# Open Questions

This file tracks unresolved questions about droidtape. It is the place to record uncertainty **instead of guessing**.

- The **SRS** (`docs/SRS.md`) says *what* the product must do.
- **ADRs** (`docs/decisions/`) record *how and why* once a question is decided.
- This file holds everything still undecided, linked to requirement IDs.

## How to use this file

1. Add a new row with the next free `OI-` number. Keep it to one clear question.
2. Link the requirement IDs it affects (for example `FR-RPL-006`).
3. Set the status: `Open`, `Investigating`, `Proposed` (an ADR draft exists), or `Resolved`.
4. When resolved, link the ADR that records the decision. Do **not** delete resolved rows; keep them as history.
5. Automated tools and contributors: if the SRS is silent or ambiguous about something you need, add a question here and stop short of inventing the answer.

## Questions

| ID | Question | Related | Status | Notes / Resolution |
|---|---|---|---|---|
| OI-1 | Final project name, with conflict check across code hosts, package registries, and trademarks. | All | Resolved | Name `droidtape` chosen in [ADR-0001](decisions/0001-project-name.md), which also records the conflict and trademark checks. |
| OI-2 | Final license selection. | NFR-OSS-001 | Resolved | Apache-2.0 (see `LICENSE`). Record in an ADR if not already captured. |
| OI-3 | Minimum supported Android version. | NFR-POR-002 | Open | API 28 (Android 9) proposed, lowered from API 29 because the available test phone (Samsung SM-J415F) runs API 28. The spike ran on API 28 without problems; one phone only. |
| OI-4 | Which two MCP-capable agent clients are the release verification targets. | NFR-POR-004 | Open | |
| OI-5 | Default visual and structural comparison tolerances and ignore-regions for Action Replay. | FR-RPL-006 | Open | Deferred with Action Replay. Needs real recordings to calibrate. |
| OI-6 | Is a numeric flakiness score needed beyond the "mixed outcomes" indicator? | FR-TST-007 | Open | |
| OI-7 | Exact assertion vocabulary and expression syntax for Task Specs. | FR-TST-003, FR-TST-004 | Open | |
| OI-8 | Validate performance targets against real measurements. | NFR-PERF-* | Open | Measure during the spike; revise targets if unrealistic. NFR-PERF-001 excludes device time, so it would pass even with the multi-second UI captures in OI-16. Consider a separate end-to-end observation target. |
| OI-9 | Default redaction rules shipped with the product (for example, password fields). | FR-REC-006 | Open | |
| OI-10 | Privacy handling of model-call data (prompts and responses may contain sensitive content). | FR-AGI-004, FR-REC-006 | Open | |
| OI-11 | Implementation language(s) and overall stack for the core. | C-4, NFR-OSS-004 | Resolved | Python, see [ADR-0002](decisions/0002-language-and-stack.md). |
| OI-12 | Should Observation Replay also replay recorded **model outputs** (so replay needs no model calls), or only recorded observations? | FR-RPL-002, FR-AGI-004 | Open | As specified, the agent still calls its model during Observation Replay, so replay can cost money. README wording should not claim "no model spend" until this is decided. |
| OI-13 | Are SDKs needed for v1, given agents connect through MCP with no code changes? | FR-AGI-001 | Open | Likely unnecessary for v1; revisit after the spike. |
| OI-14 | Package-name placeholders: which registries hold placeholder releases, and what is their maintenance plan (tokens, 2FA, ownership)? | ADR-0001 | Open | Keep README status and ADR consequences consistent with what is actually published. |
| OI-15 | Is DCO sign-off the right contribution requirement, or is the license's contribution clause enough? | NFR-OSS-002 | Open | DCO is currently required in the README and `CONTRIBUTING.md`, and checked on pull requests by `.github/workflows/dco.yml`, which also requires the sign-off to match the commit's author. Still to confirm: whether to keep the requirement. |
| OI-16 | Method for obtaining structured UI information from the device, and its speed and reliability limits. | FR-DEV-003, FR-DEV-006, NFR-PERF-001 | Resolved | [ADR-0004](decisions/0004-device-access.md) selects a persistent on-device helper: about 0.18 s per capture, against 2.2 s for `uiautomator dump`. Reliability on other devices and screens is untested. |
| OI-20 | Should actions wait for the screen to settle, or report whether it changed? | FR-DEV-010 | Resolved | Both. After each action except `wait`, droidtape waits for the UI tree to change and stop changing, then reports the result. On a Settings search result, 0 of 3 immediate reads showed the finished screen, against 3 of 3 with settling, which made each tap about 0.9 s longer. The limits are first guesses from one phone, and slow-loading content can still appear later. |
| OI-21 | Should status bar and navigation items be left out of what agents see and what is recorded by default? | FR-REC-006, FR-DEV-003 | Resolved | Yes. Status and navigation bars are removed from UI trees, and the status bar and notification pop-ups are blacked out in screenshots, before anything is shown or saved. A notification shade the agent opens stays visible. `serve --include-status-bar` turns this off. A pop-up that appears between reading the tree and taking the screenshot can still be captured. |
| OI-22 | Should an action return the new list of elements, so an agent need not observe before every action? | FR-DEV-004, FR-REC-010 | Resolved | Yes. Each action returns the new elements, or only the changed ones, and an element keeps its ref while it stays unchanged on screen. Refs are never reused: at first they were renumbered after each action, so when an agent sent several taps at once, later ones hit neighbouring keys. This look counts as an observation of the next step. A screenshot of it is recorded but not sent to the agent, and the recording says so. |
| OI-23 | How should settling treat screens that never stop changing? | FR-DEV-010 | Open | With a running stopwatch, taps took over 4 s, the full limit, which made short laps impossible to time. |
| OI-24 | What should happen when the screen has changed between the agent's last look and its next action? | FR-DEV-005, FR-REC-001 | Resolved | Elements are checked right before a tap or long-press. If the target has moved, changed, or gone, the action is refused and the agent gets the new elements. For other actions, and for taps by coordinates, the action goes ahead, the agent is told, and the screen just before it is recorded. A change in the fraction of a second between check and tap can still be missed. Origin: a tap on `=` in Calculator had no effect once, and could not be reproduced in 6 tries. The screens recorded before and after were identical, but the check just before the tap differed, so something was probably on screen briefly. That check was not recorded then. |
| OI-25 | How can the on-device helper be kept off the network? | NFR-SEC-001, NFR-SEC-002, ADR-0004 | Resolved | uiautomator2 starts its helper listening on all of the device's network interfaces, open to anyone. droidtape now starts it through its own launcher (`helper/`), which listens only on the device's loopback address, on a random port, and drops connections that do not begin with a random per-session key. On the test phone, requests without the key, with a wrong key, and with the key sent as a web header all failed. |
| OI-26 | Why does the on-device helper sometimes quit while starting? | FR-DEV-001, ADR-0004 | Open | Seen three times on the test phone, twice in the unplug test, but in none of six starts in a row. It is started up to three times, a second apart, which has worked each time so far. |
| OI-27 | Should the safety policy also block specific actions inside an allowed app, such as uninstalling or resetting? | FR-DEV-008 | Open | `serve --allow-app` limits which apps an agent can see and use. Blocking specific actions is not built. |
| OI-17 | Contact addresses for security reports and Code of Conduct enforcement. | NFR-OSS-002 | Resolved | Contact address set to leminegeso@gmail.com in `SECURITY.md` and `CODE_OF_CONDUCT.md`. |
| OI-18 | Default tolerances for action equivalence in Observation Replay (tap distance, swipe direction and distance). | FR-RPL-011 | Open | Needs real recordings to calibrate. |
| OI-19 | Build device access, or record through an existing Android MCP server as a proxy? | EI-AGT-001, FR-DEV-003, FR-DEV-004 | Resolved | Build one, see [ADR-0004](decisions/0004-device-access.md). A proxy worked with `android-mcp-server`, but could not capture its screenshots. Several servers exist, for example [Android-MCP](https://github.com/CursorTouch/Android-MCP) and [android-mcp-server](https://pypi.org/project/android-mcp-server/). Only the second was tried. |

## Measurements

### 2026-12-24: capture latency (OI-8, OI-16)

Samsung SM-J415F, Android 9 (API 28), 720x1480, connected through `adb`. Seven sequential samples each, timed on the host. Screen content was not controlled, so treat these as rough figures.

| Command | Median | Range |
|---|---|---|
| `adb shell true` (baseline) | 38 ms | 31-44 ms |
| `adb exec-out screencap -p` | 692 ms | 658-925 ms |
| `adb exec-out uiautomator dump /dev/tty` | 3,315 ms | 2,199-4,643 ms |

## Planned decision records

| ADR | Topic | Depends on |
|---|---|---|
| ADR-0001 | Project name | Done |
| ADR-0002 | Implementation language and stack | Done |
| ADR-0003 | Recording format and versioning | FR-REC-004, FR-REC-005, EI-FILE-001 |
| ADR-0004 | Device access and UI-hierarchy capture | Done |
| ADR-0005 | Agent-facing interface structure | EI-AGT-001 to EI-AGT-003 |
| ADR-0006 | Storage layout for recordings | FR-REC-003, NFR-REL-001 |

### 2026-12-24: spike comparison (OI-8, OI-16, OI-19)

Same phone, one method at a time. The first five rows were measured on the Settings screen, the rest on the home screen. "Helper" is the uiautomator2 3.15.3 on-device service.

| Operation | Samples | Median | Range |
|---|---|---|---|
| UI tree: `uiautomator dump` | 5 | 2,243 ms | 2,198-2,310 ms |
| UI tree: helper | 20 | 181 ms | 150-236 ms |
| Screenshot: `screencap -p` | 7 | 711 ms | 700-744 ms |
| Key event: `adb shell input` | 7 | 1,022 ms | 992-1,123 ms |
| Helper first start, including one UI tree | 1 | 7,747 ms | - |
| Screenshot: helper | 10 | 197 ms | 191-667 ms |
| UI tree and screenshot: helper | 10 | 460 ms | 435-503 ms |
| Home key: helper | 5 | 1,149 ms | 220-1,159 ms |

A follow-up measured other input through the helper: tap 222 ms (6 samples, 218-238 ms), an ignored key 120 ms (6 samples), and a 0.2 s swipe 807 ms (4 samples). So the Home key and swipes are slow, not input in general.

The spike code is in `spikes/device-mcp/` and is not product code.

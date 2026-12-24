# ADR-0004: Device access and UI-hierarchy capture

- Status: Accepted
- Date: 2026-12-24

## Context
OI-16 asks how to read the UI hierarchy quickly and reliably. OI-19 asks whether to build device access or record through an existing Android MCP server. A spike compared the options on one phone (Samsung SM-J415F, Android 9). Figures are in [open questions](../open-questions.md#measurements).

## Options for reading the UI hierarchy
- **`uiautomator dump`**: nothing to deploy, but about 2.2 s per capture on the Settings screen.
- **Persistent helper from [uiautomator2](https://github.com/openatx/uiautomator2)** (MIT): about 0.18 s per capture on the same screen. It copies one file to `/data/local/tmp` and runs it through `adb`. It needs no root and no installed app. First use took about 8 s.

## Options for agent access
- **Proxy in front of an existing MCP server**: worked with `android-mcp-server` 0.1.1. It forwarded calls unchanged, and finished steps survived a forced kill. Two problems:
  - Its screenshot tool writes a file on the host and returns only text, so the recording had no image.
  - Tool names differ between servers, so each needs a mapping of which tools are actions.
- **Own MCP server**: more to build, but controls what is captured, redacted, and blocked.

## Decision
1. Read the UI hierarchy through the persistent helper, with `uiautomator dump` as a fallback.
2. Build a small MCP server for v0.1 instead of depending on a proxy.

## Consequences
- droidtape would depend on a third-party binary that runs on the user's phone. This must be documented, and the file removable.
- Session start needs a visible "preparing device" state, because first use is slow.
- As shipped by uiautomator2, the helper listens on all of the phone's network interfaces and accepts anyone. droidtape therefore starts it through its own small launcher, which is limited to the phone itself and needs a key (OI-25).
- The launcher and `helper.py` rely on uiautomator2 internals, so the dependency is pinned to one minor version. Upgrades need a check on a real device.

## Not yet tested
- Other phones and Android versions, emulators, and long sessions.
- Animated screens, games, and web content.
- Other MCP servers, such as Android-MCP, which may return screenshots differently.
- A real agent making the calls. The spike used a scripted client.

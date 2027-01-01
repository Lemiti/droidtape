# droidtape

**Record, replay, and regression-test AI agents that operate Android devices.**

> ⚠️ **Status: pre-alpha.** Under active development. Recording, viewing, and comparing runs work when installed from source. Replay is not built yet, and APIs and file formats will change. Any package published under this name is a placeholder with no functionality.

## Why

AI agents that drive a phone (tapping, typing, reading the screen) are non-deterministic and hard to debug. When an agent fails, you can't see exactly what it saw or why it acted, and when you change a prompt or model you can't tell whether you made things better or worse.

droidtape gives you a "tape" of every agent run so you can inspect it, replay it, and test against it.

## What it will do

Recording and comparing work today. Replay and automatic repeated runs are planned.

- **Record**: capture each step of an agent run: screenshot, UI tree, the agent's action, and timing. Cost is planned.
- **Replay**: feed a recorded run's observations back to your agent without a device, and detect the first point where the agent's behavior meaningfully diverges. (Your agent may still call its model during replay.)
- **Regression-test**: run a task N times on a device or emulator and compare pass rate, steps, and cost against a baseline, with CI-friendly output.
- **Diff**: see where failed runs first went a different way from successful ones.

Agents connect through the Model Context Protocol (MCP), so MCP-capable agents can be recorded without code changes. Agents that call `adb` directly will need adapting.

## Planned releases

- **v0.1**: record an agent on one device and inspect the run in a simple viewer. Works from source.
- **v0.2**: run tasks repeatedly and compare pass rates. Comparing runs you recorded already works; running them automatically does not.
- **v1.0**: replay recorded observations without a device, plus the remaining required features.

See the [delivery order](docs/SRS.md#81-delivery-order) for details.

## Requirements

- Android SDK platform-tools (`adb`) installed and on your `PATH`
- An Android device (recommended) or emulator, with developer debugging enabled

## Quick start

There is no usable package release yet, so install from source. You need Python 3.11 or later.

```bash
git clone https://github.com/Lemiti/droidtape.git
cd droidtape
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/droidtape devices
```

Then add droidtape to your agent as an MCP server that runs this command, using absolute paths:

```bash
/path/to/droidtape/.venv/bin/droidtape serve --runs-dir /path/to/runs
```

For example, with Claude Code:

```bash
claude mcp add droidtape -- /path/to/droidtape/.venv/bin/droidtape serve --runs-dir /path/to/runs
```

Give your agent a task, then look at what it did:

```bash
.venv/bin/droidtape runs --runs-dir /path/to/runs
.venv/bin/droidtape show RUN_ID --runs-dir /path/to/runs
.venv/bin/droidtape view --runs-dir /path/to/runs
```

`view` prints a local web address where you can step through each run, with every tap marked on the screenshot. Steps worth a look, such as text that changed with no action recorded, show the screens before and after side by side, and what the agent had seen. It works offline and only accepts connections from your computer.

On first use, droidtape copies two files to `/data/local/tmp` on the device: `u2.apk`, a helper from the [uiautomator2](https://github.com/openatx/uiautomator2) project, and `droidtape-launcher.jar`, which starts it. Neither is installed as an app. To remove them, run `adb shell rm /data/local/tmp/u2.apk /data/local/tmp/droidtape-launcher.jar`.

While it runs, the helper accepts connections only from the device itself, and only with a secret key that changes every session.

### Did my change make the agent better or worse?

Record several runs of the same task into one folder, change your prompt or model, and record the same number into another. Then compare them:

```bash
.venv/bin/droidtape compare runs/before runs/after --expect-text '1,081'
```

It reports the success rate, steps, and time of each group, where failed runs first went a different way, and a verdict: better, worse, no difference found, or can't tell. "No difference found" means both groups succeeded equally often, not that they are proven equal, so it also says how far apart they could still be. The verdict covers success only; if one group usually took more steps or time, that is pointed out separately.

Two versions can succeed equally often while one struggles more. So `compare` also counts, and lists by step:

- **Failed:** actions that did not work. Actions refused by `--allow-app` are not included.
- **Cleared:** times the agent erased something it had typed. It recognizes common clear and delete keys, so it can miss some.
- **Repeated:** stretches of 5 or more actions the agent had already done in the same run.
- **Stuck:** the same action 3 or more times on a screen that looks the same each time, such as submitting a form again and again. It compares text, not pictures, so it can mistake a photo gallery or a PIN pad for a loop.
- **Changed:** the text in the active field changed although the agent did nothing. Something else touched the phone, or the app changed it.

These are clues, not proof of a mistake: some tasks need repeated work, and a phone can also get in the way.

Small groups only reveal a collapse. This is how often `compare` would notice a real drop in success:

| Real drop | 10 runs each | 30 runs each | 80 runs each |
|---|---|---|---|
| 90% to 50% | 30% | 91% | 100% |
| 90% to 70% | 6% | 37% | 87% |
| 90% to 80% | 1% | 10% | 35% |

Decide how many runs to record before you start. Comparing again and again until a verdict appears makes false alarms more likely.

- `--expect-text` counts a run as successful only if its last screen shows that text, or the one before the agent went to the home screen at the end. Without it, droidtape believes what the agent reported. If the text was already on the first recorded screen, the run still counts but is listed under "Check these runs".
- Runs cut short by a disconnect are left out and listed. Use `--exclude RUN_ID` to leave out others, such as one interrupted by a phone call. Choose these for what interrupted them, not for their result.
- `--any-task` allows runs whose task is worded differently.
- `--json` prints the full result for scripts.

## Privacy note

Recordings contain screenshots and UI content from your device and may include personal information. Recordings are ignored by git by default; never commit recordings from a real account.

The status bar and notification pop-ups are hidden by default, because they name who sent you messages. The on-screen keyboard is hidden too, because it can suggest words, names, and clipboard text you used before. Agents type without it.

**Limit which apps the agent can use.** By default it can use any app. Name the allowed ones with `serve --allow-app`, once per app, where `*` matches anything:

```bash
/path/to/droidtape/.venv/bin/droidtape serve --runs-dir /path/to/runs --allow-app 'com.android.settings*'
```

In other apps, actions are refused and the screen is neither shown to the agent nor saved. Only back, home, and launching an allowed app still work. An allowed app can still open another one, but the agent cannot see or use it. This does not limit what the agent does inside an allowed app.

**Other redaction is not available yet.** Recordings save the rest of the screen, UI text, and everything the agent types, including passwords. Use a test device and dummy accounts. `serve --no-screenshots` stops screenshots being saved, but not UI text or typed text.

## Documentation

- [Software Requirements Specification](docs/SRS.md)
- [Open questions](docs/open-questions.md)
- [Design decisions](docs/decisions/)

## Contributing and support

Contributions are welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md) and our [Code of Conduct](CODE_OF_CONDUCT.md) first. Commits must be signed off (DCO). 

- [Getting help](SUPPORT.md)
- [Reporting a security issue](SECURITY.md)
- [How decisions are made](GOVERNANCE.md)

## License

Licensed under the [Apache License 2.0](LICENSE).

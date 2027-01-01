"""Command-line interface."""

import argparse
import contextlib
import json
import os
import signal
import sys
from datetime import datetime
from pathlib import Path

from . import __version__
from .device import DeviceError
from .recording import list_runs, load_run, summarize


def _devices(args) -> None:
    from .android import list_devices

    devices = list_devices()
    if args.json:
        print(json.dumps(devices, indent=2))
    elif not devices:
        print("No devices found. Connect one and turn on USB debugging.")
    for d in devices if not args.json else ():
        print(f"{d['serial']}  {d['state']}  {d['model']}  Android {d['android_version'] or '?'}")


def _on_stop(action) -> None:
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, action)


def _serve(args) -> None:
    from .android import AndroidDevice, list_devices, select_device
    from .policy import AppPolicy
    from .server import Session, build_server

    session = Session(
        lambda: AndroidDevice(select_device(args.device, list_devices())),
        args.runs_dir.resolve(),
        save_screenshots=not args.no_screenshots,
        include_status_bar=args.include_status_bar,
        policy=AppPolicy(args.allow_app),
    )

    def close():
        _on_stop(signal.SIG_IGN)  # closing twice at once would never finish
        session.close()

    def stop(number, _):
        close()
        os._exit(128 + number)  # a normal exit would wait for input that may never come

    _on_stop(stop)  # some agents' programs stop droidtape this way when they finish
    try:
        build_server(session).run()
    finally:
        close()


def _runs(args) -> None:
    runs = [summarize(p) for p in list_runs(args.runs_dir)]
    if args.json:
        print(json.dumps(runs, indent=2))
    elif not runs:
        print(f"No runs in {args.runs_dir}.")
    else:
        for r in runs:
            status = r["status"] + (f"/{r['outcome']}" if r["outcome"] else "")
            print(f"{r['run_id']}  {status:20}  {r['steps']:3} steps  {r['task'] or '(no task)'}")


def _view(args) -> None:
    from .viewer import ViewerServer

    if not args.runs_dir.is_dir():
        raise DeviceError(f"There is no folder {args.runs_dir}. Choose one with --runs-dir.")
    try:
        server = ViewerServer(args.runs_dir, args.port)
    except OSError as e:
        raise DeviceError(f"Could not use port {args.port}: {e}. Try another --port.") from e
    with server:
        print(f"Viewing {args.runs_dir} at {server.url} (press Ctrl+C to stop)", flush=True)
        with contextlib.suppress(KeyboardInterrupt):
            server.serve_forever()


def _describe_action(action: dict | None) -> str:
    if action is None:
        return "(no action)"
    params = {k: v for k, v in action["params"].items() if v is not None}
    element = params.get("element")
    if isinstance(element, dict):
        names = ("text", "description", "label", "resource_id")
        label = next((element[n] for n in names if element.get(n)), "")
        params["element"] = label or f"unlabelled {element['type']}"
    text = f"{action['name']} " + " ".join(f"{k}={v!r}" for k, v in params.items())
    return text if action["ok"] else f"{text}  FAILED: {action['error']}"


def _show(args) -> None:
    path = args.runs_dir / args.run_id
    if not (path / "events.jsonl").is_file():
        raise DeviceError(f"No run {args.run_id} in {args.runs_dir}. Run: droidtape runs")
    run = load_run(path)
    if args.json:
        print(json.dumps(run, indent=2))
        return
    device = run["device"]
    print(f"Run      {run['run_id']}")
    print(f"Task     {run['task'] or '(none)'}")
    print(f"Status   {run['status']}" + (f" ({run['outcome']})" if run["outcome"] else ""))
    if run["reason"]:
        print(f"Note     {run['reason']}")
    if run.get("continues"):
        print(f"Follows  {run['continues']}, which was cut short")
    if run.get("allowed_apps"):
        print(f"Apps     only {', '.join(run['allowed_apps'])}")
    print(f"Device   {device['model']}, Android {device['android_version']}")
    print(
        f"Started  {datetime.fromtimestamp(run['started']):%Y-%m-%d %H:%M:%S}, "
        f"lasted {run['duration']:.1f} s\n"
    )
    for number, step in enumerate(run["steps"], 1):
        seen = step["observations"][-1] if step["observations"] else None
        app = seen["screen"]["app"] if seen else "not observed"
        degraded = " [no UI tree]" if seen and seen["degraded"] else ""
        if seen and seen.get("withheld"):
            degraded = " [not allowed, content hidden]"
        no_change = step["settled"] and step["settled"]["changed"] is False
        note = "  (no lasting change)" if no_change else ""
        note += "  (screen had already changed)" if step["just_before"] else ""
        print(f"{number:3}  {app}{degraded}\n     {_describe_action(step['action'])}{note}")
        if seen and seen["screenshot"]:
            print(f"     {path / seen['screenshot']}")


def _compare(args) -> None:
    from .compare import compare, render

    for folder in (args.before, args.after):
        if not folder.is_dir():
            raise DeviceError(f"There is no folder {folder}.")
    report = compare(
        args.before,
        args.after,
        expect_text=args.expect_text,
        exclude=args.exclude,
        any_task=args.any_task,
    )
    print(json.dumps(report, indent=2) if args.json else render(report))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="droidtape", description="Record AI agents that operate Android devices."
    )
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(required=True, metavar="COMMAND")

    def command(name, run, help, example):
        sub = commands.add_parser(name, help=help, description=help, epilog=f"Example: {example}")
        sub.set_defaults(run=run)
        return sub

    def runs_dir(sub):
        sub.add_argument(
            "--runs-dir",
            type=Path,
            default=Path("runs"),
            help="folder holding recordings (default: ./runs)",
        )

    sub = command("devices", _devices, "List connected Android devices.", "droidtape devices")
    sub.add_argument("--json", action="store_true", help="print JSON")

    sub = command(
        "serve",
        _serve,
        "Run the MCP server an agent connects to, over stdio.",
        "droidtape serve --runs-dir ~/droidtape-runs",
    )
    sub.add_argument("--device", metavar="SERIAL", help="device to use if several are connected")
    sub.add_argument(
        "--allow-app",
        action="append",
        metavar="PACKAGE",
        help="limit the agent to this app; repeat for more, and * matches anything, "
        "for example 'com.android.settings*' (default: any app)",
    )
    sub.add_argument(
        "--no-screenshots",
        action="store_true",
        help="do not save screenshots (UI text is still saved)",
    )
    sub.add_argument(
        "--include-status-bar",
        action="store_true",
        help="show and record the status bar, including who sent notifications",
    )
    runs_dir(sub)

    sub = command("runs", _runs, "List recorded runs, newest first.", "droidtape runs --json")
    sub.add_argument("--json", action="store_true", help="print JSON")
    runs_dir(sub)

    sub = command("show", _show, "Show the steps of a run.", "droidtape show RUN_ID")
    sub.add_argument("run_id", metavar="RUN_ID")
    sub.add_argument("--json", action="store_true", help="print JSON")
    runs_dir(sub)

    sub = command(
        "compare",
        _compare,
        "Compare two folders of runs of one task: did the agent get better or worse?",
        "droidtape compare runs/before runs/after --expect-text '1,081'",
    )
    sub.add_argument("before", type=Path, metavar="BEFORE", help="folder of runs before the change")
    sub.add_argument("after", type=Path, metavar="AFTER", help="folder of runs after the change")
    sub.add_argument(
        "--expect-text",
        metavar="TEXT",
        help="count a run as successful only if its last screen shows this text "
        "(default: believe the agent)",
    )
    sub.add_argument(
        "--exclude", action="append", metavar="RUN_ID", help="leave out this run; repeat for more"
    )
    sub.add_argument(
        "--any-task",
        action="store_true",
        help="compare even if the task is worded differently between runs",
    )
    sub.add_argument("--json", action="store_true", help="print JSON")

    sub = command("view", _view, "Browse recordings in a local web page.", "droidtape view")
    sub.add_argument("--port", type=int, default=8737, help="port to use (default: 8737)")
    runs_dir(sub)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        args.run(args)
    except (DeviceError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

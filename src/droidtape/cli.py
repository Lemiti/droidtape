"""Command-line interface."""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from . import __version__
from .device import DeviceError
from .recording import list_runs, load_run


def _devices(args) -> None:
    from .android import list_devices

    devices = list_devices()
    if args.json:
        print(json.dumps(devices, indent=2))
    elif not devices:
        print("No devices found. Connect one and turn on USB debugging.")
    for d in devices if not args.json else ():
        print(f"{d['serial']}  {d['state']}  {d['model']}  Android {d['android_version'] or '?'}")


def _serve(args) -> None:
    from .android import AndroidDevice, list_devices, select_device
    from .server import Session, build_server

    session = Session(
        lambda: AndroidDevice(select_device(args.device, list_devices())),
        args.runs_dir.resolve(),
        save_screenshots=not args.no_screenshots,
    )
    try:
        build_server(session).run()
    finally:
        session.close()


def _summary(path: Path) -> dict:
    try:
        run = load_run(path)
    except (OSError, ValueError, KeyError):
        return {"run_id": path.name, "status": "unreadable", "outcome": None, "task": "",
                "steps": 0, "started": None, "duration": None}
    return {k: run[k] for k in ("run_id", "status", "outcome", "task", "started", "duration")} | {
        "steps": len(run["steps"])
    }


def _runs(args) -> None:
    runs = [_summary(p) for p in list_runs(args.runs_dir)]
    if args.json:
        print(json.dumps(runs, indent=2))
    elif not runs:
        print(f"No runs in {args.runs_dir}.")
    else:
        for r in runs:
            status = r["status"] + (f"/{r['outcome']}" if r["outcome"] else "")
            print(f"{r['run_id']}  {status:20}  {r['steps']:3} steps  {r['task'] or '(no task)'}")


def _describe_action(action: dict | None) -> str:
    if action is None:
        return "(no action)"
    params = {k: v for k, v in action["params"].items() if v is not None}
    element = params.get("element")
    if isinstance(element, dict):
        label = element["text"] or element["description"] or element["resource_id"]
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
    print(f"Device   {device['model']}, Android {device['android_version']}")
    print(f"Started  {datetime.fromtimestamp(run['started']):%Y-%m-%d %H:%M:%S}, "
          f"lasted {run['duration']:.1f} s\n")
    for number, step in enumerate(run["steps"], 1):
        seen = step["observations"][-1] if step["observations"] else None
        app = seen["screen"]["app"] if seen else "not observed"
        degraded = " [no UI tree]" if seen and seen["degraded"] else ""
        no_change = step["settled"] and step["settled"]["changed"] is False
        note = "  (no lasting change)" if no_change else ""
        print(f"{number:3}  {app}{degraded}\n     {_describe_action(step['action'])}{note}")
        if seen and seen["screenshot"]:
            print(f"     {path / seen['screenshot']}")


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
        sub.add_argument("--runs-dir", type=Path, default=Path("runs"),
                         help="folder holding recordings (default: ./runs)")

    sub = command("devices", _devices, "List connected Android devices.", "droidtape devices")
    sub.add_argument("--json", action="store_true", help="print JSON")

    sub = command("serve", _serve, "Run the MCP server an agent connects to, over stdio.",
                  "droidtape serve --runs-dir ~/droidtape-runs")
    sub.add_argument("--device", metavar="SERIAL", help="device to use if several are connected")
    sub.add_argument("--no-screenshots", action="store_true",
                     help="do not save screenshots (UI text is still saved)")
    runs_dir(sub)

    sub = command("runs", _runs, "List recorded runs, newest first.", "droidtape runs --json")
    sub.add_argument("--json", action="store_true", help="print JSON")
    runs_dir(sub)

    sub = command("show", _show, "Show the steps of a run.", "droidtape show RUN_ID")
    sub.add_argument("run_id", metavar="RUN_ID")
    sub.add_argument("--json", action="store_true", help="print JSON")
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

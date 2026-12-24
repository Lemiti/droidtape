import asyncio
import json
import subprocess
import sys

import pytest
from mcp import Client
from simulated import JPEG, SimulatedDevice

from droidtape.android import select_device
from droidtape.cli import main
from droidtape.device import DeviceError, parse_elements
from droidtape.recording import list_runs, load_run
from droidtape.server import Session, build_server


def drive(tmp_path, calls, device=None, close=True, **options):
    """Make tool calls as an MCP client; return the results and the recorded runs."""
    device = device or SimulatedDevice()
    session = Session(lambda: device, tmp_path / "runs", options.get("save_screenshots", True))

    async def go():
        results = []
        async with Client(build_server(session)) as client:
            for call in calls:
                if callable(call):
                    call()
                else:
                    results.append(await client.call_tool(call[0], call[1]))
        return results

    results = asyncio.run(go())
    if close:
        session.close()
    return results, [load_run(p) for p in reversed(list_runs(tmp_path / "runs"))]


def test_records_a_run_and_acts_on_elements(tmp_path):
    device = SimulatedDevice()
    results, [run] = drive(tmp_path, [
        ("start_run", {"task": "save it", "agent": "test"}),
        ("observe", {}),
        ("tap", {"element": 1}),
        ("observe", {"include_screenshot": False}),
        ("end_run", {"outcome": "success"}),
    ], device)
    assert not any(r.is_error for r in results)
    assert [c.type for c in results[1].content] == ["text", "image"]
    assert "[1] Button text='Save' id=app:id/save (100,200)-(300,280)" in results[1].content[0].text
    assert ("tap", 200, 240) in device.calls
    assert (run["task"], run["status"], run["outcome"]) == ("save it", "completed", "success")
    first, last = run["steps"]
    assert first["action"]["params"]["element"]["text"] == "Save"
    seen = first["observations"][0]
    assert (tmp_path / "runs" / run["run_id"] / seen["screenshot"]).read_bytes() == JPEG
    assert last["action"] is None and last["observations"][0]["screenshot"] is None


def test_element_refs_expire_and_failures_are_recorded(tmp_path):
    device = SimulatedDevice()
    results, [run] = drive(tmp_path, [
        ("observe", {}),
        ("tap", {"element": 99}),
        ("press_key", {"key": "back"}),
        ("tap", {"element": 1}),
        ("tap", {"x": 5}),
    ], device)
    assert [r.is_error for r in results] == [False, True, False, True, True]
    assert "Call observe first" in results[3].content[0].text
    assert not [c for c in device.calls if c[0] == "tap"]
    assert [s["action"]["ok"] for s in run["steps"]] == [False, True, False, False]


def test_implicit_run_and_abandoned_explicit_run(tmp_path):
    _, [run] = drive(tmp_path / "a", [("observe", {})])
    assert run["implicit"] and run["status"] == "completed"
    _, [run] = drive(tmp_path / "b", [("start_run", {"task": "t"}), ("observe", {})])
    assert not run["implicit"] and run["status"] == "aborted"


def test_disconnect_keeps_steps_and_marks_run_errored(tmp_path):
    device = SimulatedDevice()
    results, [run] = drive(tmp_path, [
        ("observe", {}),
        ("press_key", {"key": "home"}),
        lambda: setattr(device, "connected", False),
        ("press_key", {"key": "back"}),
    ], device)
    assert results[-1].is_error and "disconnected" in results[-1].content[0].text
    assert run["status"] == "errored" and "disconnected" in run["reason"]
    assert [s["action"]["ok"] for s in run["steps"]] == [True, False]


def test_missing_tree_is_degraded_but_usable(tmp_path):
    results, [run] = drive(tmp_path, [("observe", {})], SimulatedDevice(tree=None))
    assert "UI tree unavailable" in results[0].content[0].text
    assert run["steps"][0]["observations"][0]["degraded"]


def test_screenshots_can_be_kept_out_of_recordings(tmp_path):
    results, [run] = drive(tmp_path, [("observe", {})], save_screenshots=False)
    assert results[0].content[1].type == "image"
    assert run["steps"][0]["observations"][0]["screenshot"] is None
    assert not list((tmp_path / "runs").glob("*/screens/*"))


def test_interrupted_run_is_readable(tmp_path):
    drive(tmp_path, [("observe", {}), ("press_key", {"key": "home"})], close=False)
    [path] = list_runs(tmp_path / "runs")
    with open(path / "events.jsonl", "ab") as f:
        f.write(b'{"type": "acti')
    run = load_run(path)
    assert run["status"] == "incomplete" and len(run["steps"]) == 1


def test_no_device_is_a_clear_tool_error(tmp_path):
    def fail():
        raise DeviceError("No Android device found.")

    session = Session(fail, tmp_path / "runs", True)

    async def go():
        async with Client(build_server(session)) as client:
            return await client.call_tool("observe", {})

    result = asyncio.run(go())
    assert result.is_error and "No Android device found" in result.content[0].text


def test_parse_elements_skips_noise_and_reports_state():
    elements = parse_elements(SimulatedDevice().tree)
    assert [e.type for e in elements] == ["Button", "EditText"]
    assert "disabled" in elements[1].states
    assert parse_elements("<broken") == []


def test_device_selection_never_guesses():
    a, b = ({"serial": s, "state": "device"} for s in "ab")
    assert select_device(None, [a]) == "a"
    assert select_device("b", [a, b]) == "b"
    locked = {"serial": "a", "state": "unauthorized"}
    for requested, devices in [(None, []), (None, [a, b]), ("c", [a]), (None, [locked])]:
        with pytest.raises(DeviceError):
            select_device(requested, devices)


def test_cli_lists_and_shows_runs(tmp_path, capsys):
    _, [run] = drive(tmp_path, [("observe", {}), ("tap", {"element": 1})])
    where = ["--runs-dir", str(tmp_path / "runs")]
    assert main(["runs", "--json", *where]) == 0
    assert json.loads(capsys.readouterr().out)[0]["steps"] == 1
    assert main(["show", run["run_id"], *where]) == 0
    assert "tap element='Save'" in capsys.readouterr().out
    assert main(["show", "nope", *where]) == 2


def test_cli_does_not_load_device_or_server_libraries():
    code = (
        "import sys, droidtape.cli; "
        "sys.exit(any(m in sys.modules for m in ('mcp', 'uiautomator2')))"
    )
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0

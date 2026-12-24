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
from droidtape.settle import SettlePolicy, fingerprint, wait_until_settled

FAST = SettlePolicy(reaction=0, limit=0, interval=0)


def drive(tmp_path, calls, device=None, close=True, **options):
    """Make tool calls as an MCP client; return the results and the recorded runs."""
    device = device or SimulatedDevice()
    save = options.get("save_screenshots", True)
    session = Session(lambda: device, tmp_path / "runs", save, FAST)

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


def settle_over(readings, before="A"):
    """Settle on a fake clock where each reading takes 0.2 s; the last reading repeats."""
    now = [0.0]
    tree = '<h><node text="{}"/></h>'.format

    def read():
        now[0] += 0.2
        text = readings.pop(0) if len(readings) > 1 else readings[0]
        return text and tree(text)

    def sleep(seconds):
        now[0] += seconds

    return wait_until_settled(
        read, fingerprint(tree(before)), SettlePolicy(), clock=lambda: now[0], sleep=sleep
    )


def test_settle_waits_for_a_late_change_to_finish():
    readings = ["A", "A", "B", "C", "C", "D"]
    result = settle_over(readings)
    assert (result.changed, result.stable, readings) == (True, True, ["D"])


def test_settle_reports_no_change_endless_change_and_no_tree():
    unchanged = settle_over(["A"])
    assert unchanged.changed is False and 1.0 <= unchanged.duration < 1.5
    endless = settle_over([str(n) for n in range(100)])
    assert endless.changed and not endless.stable and endless.duration < 4.5
    assert settle_over([None]).changed is None


def test_settle_ignores_a_flicker():
    result = settle_over(["", "A"])
    assert result.changed is None  # an unreadable tree is not a flicker
    result = settle_over(["B", "A"])
    assert result.changed is False and result.stable


def test_settle_doubts_a_screen_of_only_system_ui():
    app = '<h><node text="x"/></h>'
    shade = '<h><node text="{}" package="com.android.systemui"/></h>'
    now = [0.0]

    def settle(before, readings):
        now[0] = 0.0

        def read():
            now[0] += 0.2
            return readings.pop(0) if len(readings) > 1 else readings[0]

        return wait_until_settled(
            read, fingerprint(before), SettlePolicy(), lambda: now[0], lambda s: None
        )

    assert settle(app, [shade] * 4 + [app]).changed is False
    opened = settle(app, [shade])
    assert opened.changed and opened.stable and opened.duration >= 2
    assert settle(shade.format("a"), [shade.format("b")]).changed


def test_settle_ignores_the_status_bar():
    tree = '<h><node text="{}" package="com.android.systemui"/><node text="x"/></h>'
    assert fingerprint(tree.format("10:00")) == fingerprint(tree.format("10:01"))


def test_action_reports_and_records_the_screen_change(tmp_path):
    class Reacting(SimulatedDevice):
        def tap(self, x, y):
            super().tap(x, y)
            self.tree = self.tree.replace("Save", "Saved")

    results, [run] = drive(
        tmp_path, [("tap", {"x": 1, "y": 1}), ("press_key", {"key": "back"})], Reacting()
    )
    assert "The screen changed" in results[0].content[0].text
    assert "No lasting change" in results[1].content[0].text
    assert [s["settled"]["changed"] for s in run["steps"]] == [True, False]


def test_parse_elements_skips_noise_and_reports_state():
    elements = parse_elements(SimulatedDevice().tree)
    assert [e.type for e in elements] == ["Button", "EditText"]
    assert "disabled" in elements[1].states
    assert parse_elements("<broken") == []


def test_clickable_container_is_labelled_by_its_contents():
    xml = """<h><node class="Row" clickable="true" bounds="[0,0][9,9]">
    <node text="Android version" bounds="[1,1][5,5]"/></node></h>"""
    assert parse_elements(xml)[0].label == "Android version"
    assert "contains='Android version'" in parse_elements(xml)[0].describe()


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

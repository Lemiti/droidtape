import asyncio
import base64
import io
import json
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import anyio
import pytest
from mcp import Client
from PIL import Image
from simulated import JPEG, SimulatedDevice, white_screen

from droidtape.android import select_device
from droidtape.cli import main
from droidtape.device import DeviceError, parse_elements
from droidtape.policy import AppPolicy
from droidtape.privacy import KeyboardFilter, StatusBarFilter
from droidtape.recording import list_runs, load_run
from droidtape.server import Session, build_server
from droidtape.settle import SettlePolicy, fingerprint, wait_until_settled

FAST = SettlePolicy(reaction=0, limit=0, interval=0)


def drive(tmp_path, calls, device=None, close=True, **options):
    """Make tool calls as an MCP client; return the results and the recorded runs."""
    device = device or SimulatedDevice()
    save = options.get("save_screenshots", True)
    session = Session(
        lambda: device, tmp_path / "runs", save, FAST, policy=AppPolicy(options.get("apps"))
    )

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
    results, [run] = drive(
        tmp_path,
        [
            ("start_run", {"task": "save it", "agent": "test"}),
            ("observe", {}),
            ("tap", {"element": 1}),
            ("observe", {"include_screenshot": False}),
            ("end_run", {"outcome": "success"}),
        ],
        device,
    )
    assert not any(r.is_error for r in results)
    assert [c.type for c in results[1].content] == ["text", "image"]
    assert "[1] Button text='Save' id=app:id/save (100,200)-(300,280)" in results[1].content[0].text
    assert ("tap", 200, 240) in device.calls
    assert (run["task"], run["status"], run["outcome"]) == ("save it", "completed", "success")
    first, last = run["steps"]
    assert first["action"]["params"]["element"]["text"] == "Save"
    seen = first["observations"][0]
    assert (tmp_path / "runs" / run["run_id"] / seen["screenshot"]).read_bytes() == JPEG
    assert last["action"] is None and last["observations"][-1]["screenshot"] is None
    after_tap = last["observations"][0]
    assert after_tap["screenshot"] and not after_tap["screenshot_shown"]


def test_refs_survive_actions_and_failures_are_recorded(tmp_path):
    device = SimulatedDevice()
    results, [run] = drive(
        tmp_path,
        [
            ("observe", {}),
            ("tap", {"element": 99}),
            ("press_key", {"key": "back"}),
            ("tap", {"element": 1}),
            ("tap", {"x": 5}),
        ],
        device,
    )
    assert [r.is_error for r in results] == [False, True, False, False, True]
    assert [c for c in device.calls if c[0] == "tap"] == [("tap", 200, 240)]
    actions = [s["action"] for s in run["steps"] if s["action"]]
    assert [a["ok"] for a in actions] == [False, True, True, False]


def test_implicit_run_and_abandoned_explicit_run(tmp_path):
    _, [run] = drive(tmp_path / "a", [("observe", {})])
    assert run["implicit"] and run["status"] == "completed"
    _, [run] = drive(tmp_path / "b", [("start_run", {"task": "t"}), ("observe", {})])
    assert not run["implicit"] and run["status"] == "aborted"


def test_disconnect_keeps_steps_and_marks_run_errored(tmp_path):
    device = SimulatedDevice()
    results, [run] = drive(
        tmp_path,
        [
            ("observe", {}),
            ("press_key", {"key": "home"}),
            lambda: setattr(device, "connected", False),
            ("press_key", {"key": "back"}),
        ],
        device,
    )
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
    assert run["status"] == "incomplete" and len(run["steps"]) == 2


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
    )[0]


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
        )[0]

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
    assert [s["settled"]["changed"] for s in run["steps"] if s["settled"]] == [True, False]
    assert "[1] Button text='Saved'" in results[0].content[0].text
    assert "same as before" in results[1].content[0].text


def test_a_screen_that_returns_to_the_last_look_is_not_called_changed(tmp_path):
    class PopUp(SimulatedDevice):
        """Shows something else only just before the tap, which the tap dismisses."""

        def tap(self, x, y):
            super().tap(x, y)
            self.tree = usual

    device = PopUp()
    usual = device.tree
    other = usual.replace('content-desc="Name"', 'content-desc="Pop-up"')
    results, _ = drive(
        tmp_path,
        [
            ("observe", {}),
            lambda: setattr(device, "tree", other),
            ("tap", {"element": 1}),
        ],
        device,
    )
    text = results[1].content[0].text
    assert "The screen changed" not in text and "check that the action had an effect" in text


def test_queued_taps_hit_the_right_keys_when_an_element_appears(tmp_path):
    """Replays a real run: a preview appeared mid-sequence and shifted the numbering."""
    keys = "123"

    class Calculator(SimulatedDevice):
        pressed = ""

        def ui_tree(self):
            def node(text, top):
                return f'<node text="{text}" clickable="true" bounds="[0,{top}][90,{top + 90}]"/>'

            display = node(f"typed {self.pressed}", 0) + (
                node("preview", 100) if len(self.pressed) == 1 else ""
            )
            return (
                "<h>"
                + display
                + "".join(node(k, 200 + 100 * i) for i, k in enumerate(keys))
                + "</h>"
            )

        def tap(self, x, y):
            super().tap(x, y)
            self.pressed += keys[(y - 200) // 100]

    device = Calculator()
    # Refs from the first look: [1] display, [2] "1", [3] "2", [4] "3".
    results, _ = drive(
        tmp_path,
        [
            ("observe", {}),
            ("tap", {"element": 2}),
            ("tap", {"element": 3}),
            ("tap", {"element": 4}),
            ("tap", {"element": 1}),
        ],
        device,
    )
    assert device.pressed == "123"
    assert "preview" in results[1].content[0].text and "Gone: [1]" in results[1].content[0].text
    assert results[4].is_error and "is not on the screen now" in results[4].content[0].text


def test_actions_sent_together_run_in_order():
    class StubSession:
        """Stands in for a session, without a device or recording, to allow many attempts."""

        def __init__(self):
            self.lock, self.order = threading.Lock(), []

        def act_at(self, name, element, x, y):
            with self.lock:
                time.sleep(0.001)
                self.order.append(x)
            return "done"

    async def go(session):
        async with Client(build_server(session)) as client, anyio.create_task_group() as together:
            for x in range(20):
                together.start_soon(client.call_tool, "tap", {"x": x, "y": 0})

    for _ in range(20):
        session = StubSession()
        asyncio.run(go(session))
        assert session.order == list(range(20))


def test_moved_element_is_not_tapped(tmp_path):
    device = SimulatedDevice()
    shifted = device.tree.replace("[100,200][300,280]", "[100,600][300,680]")
    swapped = device.tree.replace("Save", "Delete")  # same place, different button
    for number, tree in enumerate((shifted, swapped, None)):
        device = SimulatedDevice()
        results, [run] = drive(
            tmp_path / str(number),
            [
                ("observe", {}),
                lambda device=device, tree=tree: setattr(device, "tree", tree),
                ("tap", {"element": 1}),
                ("tap", {"element": 1}),  # the old ref stays refused
                ("tap", {"element": 3}),  # the new one, after refs 1 and 2
            ],
            device,
        )
        refused, again, retried = results[1:]
        assert again.is_error
        assert refused.is_error and "was not done" in refused.content[0].text
        first = run["steps"][0]["action"]
        assert not first["ok"] and "since your last look" in first["error"]
        taps = [c for c in device.calls if c[0] == "tap"]
        if tree is None:
            assert "UI tree unavailable" in refused.content[0].text and not taps
        else:
            assert not retried.is_error and len(taps) == 1


def page(bounds, *texts, button="OK"):
    rows = "".join(
        f'<node text="{t}" bounds="[30,{900 + 50 * i}][690,{950 + 50 * i}]"/>'
        for i, t in enumerate(texts)
    )
    return (
        f'<h><node package="com.example" bounds="{bounds}">{rows}'
        f'<node text="Cancel" clickable="true" bounds="[30,1300][300,1400]"/>'
        f'<node text="{button}" clickable="true" bounds="[400,1300][690,1400]"/></node></h>'
    )


@pytest.mark.parametrize(
    "first, second",
    [
        (page("[24,880][696,1456]", "Discard draft?"), page("[24,880][696,1456]", "Delete ALL?")),
        (
            page("[0,0][720,1480]", "Step 1", "Name", "Age"),
            page("[0,0][720,1480]", "Step 2", "Card", "Date"),
        ),
    ],
)
@pytest.mark.parametrize("seen_by_agent", [True, False])
def test_queued_tap_does_not_carry_over_to_another_dialog_or_page(
    tmp_path, first, second, seen_by_agent
):
    class Dialogs(SimulatedDevice):
        def tap(self, x, y):
            super().tap(x, y)
            self.tree = second

    device = Dialogs(first)
    ok = first.count("text=")
    change = (
        [("tap", {"element": ok})] if seen_by_agent else [lambda: setattr(device, "tree", second)]
    )
    results, _ = drive(tmp_path, [("observe", {}), *change, ("tap", {"element": ok})], device)
    assert results[-1].is_error
    assert len([c for c in device.calls if c[0] == "tap"]) == seen_by_agent


@pytest.mark.parametrize("appears_at, shown", [((1,), True), (range(99), False)])
def test_popup_during_a_screenshot_is_not_shown(tmp_path, appears_at, shown):
    """The pop-up is there only while the screenshot is taken and just after."""
    app = '<node package="com.example" text="mine" bounds="[0,0][720,1480]"/>'
    popup = '<node package="com.android.systemui" text="private message" bounds="[0,{}][720,300]"/>'

    class Popup(SimulatedDevice):
        shots = 0

        def screenshot(self):
            self.shots += 1
            arrived = self.shots in appears_at
            self.tree = f"<h>{app}{popup.format(self.shots) if arrived else ''}</h>"
            return white_screen(72, 148) if not arrived else b"private"

    results, _ = drive(tmp_path, [("observe", {})], Popup(f"<h>{app}</h>"))
    content = results[0].content
    assert any(c.type == "image" for c in content) == shown
    assert ("Screenshot left out" in content[-1].text) if not shown else True
    saved = [p.read_bytes() for p in (tmp_path / "runs").rglob("*.jpg")]
    assert len(saved) == shown and b"private" not in saved


def test_flicker_before_a_tap_is_waited_out(tmp_path):
    device = SimulatedDevice()
    session = Session(lambda: device, tmp_path / "runs", True, SettlePolicy(0.5, 0, 0.01))
    session.observe(False)
    usual, reads = device.tree, []

    def flicker():
        reads.append(1)
        return "<h/>" if len(reads) < 4 else usual

    device.ui_tree = flicker
    assert session.act_at("tap", 1, None, None).startswith("tap succeeded")


def test_screen_that_changed_before_an_action_is_recorded(tmp_path):
    device = SimulatedDevice()
    other = device.tree.replace('content-desc="Name"', 'content-desc="Pop-up"')
    results, [run] = drive(
        tmp_path,
        [
            ("observe", {}),
            lambda: setattr(device, "tree", other),
            ("tap", {"element": 1}),
            ("tap", {"element": 1}),
        ],
        device,
    )
    assert "had changed since your last look" in results[1].content[0].text
    assert "had changed" not in results[2].content[0].text
    first, second = run["steps"][:2]
    saved = tmp_path / "runs" / run["run_id"] / first["just_before"]["tree"]
    assert "Pop-up" in saved.read_text() and second["just_before"] is None


def test_a_look_that_fails_halfway_does_not_break_the_next_action(tmp_path):
    class FailsOnce(SimulatedDevice):
        failed = False

        def screen_state(self):
            if not self.failed:
                self.failed = True
                raise DeviceError("Could not read the screen.")
            return super().screen_state()

    device = FailsOnce()

    def screen_changes():
        device.tree = device.tree.replace("Save", "Saved")

    (look, press), [run] = drive(
        tmp_path, [("observe", {}), screen_changes, ("press_key", {"key": "home"})], device
    )
    assert look.is_error and "Could not read the screen" in look.content[0].text
    assert not press.is_error, press.content[0].text
    assert ("press_key", "home") in device.calls
    assert run["steps"][0]["action"]["ok"]


def test_only_changed_elements_are_repeated(tmp_path):
    row = '<node text="{}" bounds="[0,{}][9,{}]"/>'
    rows = "".join(row.format(f"row {i}", i * 10, i * 10 + 9) for i in range(6))

    class Counting(SimulatedDevice):
        def tap(self, x, y):
            super().tap(x, y)
            self.tree = self.tree.replace("row 3", "row three")

    results, _ = drive(
        tmp_path, [("observe", {}), ("tap", {"x": 1, "y": 1})], Counting(f"<h>{rows}</h>")
    )
    text = results[1].content[0].text
    assert "[7]  text='row three'" in text and "Gone: [4]" in text and "row 2" not in text


SYSTEM = '<node package="com.android.systemui" bounds="[0,{}][720,{}]">'
SYSTEM += '<node text="{}" bounds="[0,0][9,9]"/></node>'
APP = '<node package="app" text="mine" bounds="[0,0][720,1480]"/>'


def tops(jpeg):
    """Return the brightness at the very top and in the middle of a screenshot."""
    image = Image.open(io.BytesIO(jpeg)).convert("L")
    return image.getpixel((5, 1)), image.getpixel((5, image.height // 2))


def test_status_bar_and_popups_never_reach_agent_or_recording(tmp_path):
    for bottom in (42, 300):  # a plain status bar, and one grown by a notification pop-up
        tree = f"<h>{SYSTEM.format(0, bottom, 'Message from Abebe')}{APP}</h>"
        where = tmp_path / str(bottom)
        results, [run] = drive(
            where, [("observe", {}), ("press_key", {"key": "back"})], SimulatedDevice(tree)
        )
        shown = "".join(c.text for r in results for c in r.content if c.type == "text")
        assert "mine" in shown and "Abebe" not in shown
        folder = where / "runs" / run["run_id"]
        saved = b"".join(p.read_bytes() for p in folder.rglob("*") if p.is_file())
        assert b"mine" in saved and b"Abebe" not in saved
        screens = [p.read_bytes() for p in folder.glob("screens/*")]
        screens.append(base64.b64decode(results[0].content[1].data))
        assert len(screens) == 3
        for screen in screens:
            top, middle = tops(screen)
            assert top < 30 and middle > 225


def test_status_bar_filter_edge_cases():
    bars = StatusBarFilter()
    shade = f"<h>{SYSTEM.format(0, 1480, 'opened')}{SYSTEM.format(1396, 1480, 'nav')}</h>"
    assert bars.apply(shade, JPEG, 720, 1480) == (shade, JPEG)
    fullscreen = f"<h>{APP}{SYSTEM.format(1396, 1480, 'nav')}</h>"
    tree, screenshot = bars.apply(fullscreen, JPEG, 720, 1480)
    assert "nav" not in tree and screenshot == JPEG
    _, screenshot = bars.apply(None, JPEG, 720, 1480)  # no tree: cover a likely bar anyway
    assert tops(screenshot)[0] < 30


def test_status_bar_can_be_included(tmp_path):
    tree = f"<h>{SYSTEM.format(0, 42, 'x')}{APP}</h>"
    session = Session(
        lambda: SimulatedDevice(tree), tmp_path / "runs", True, FAST, include_status_bar=True
    )
    assert "text='x'" in session.observe(False)[0]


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
    assert json.loads(capsys.readouterr().out)[0]["steps"] == 2
    assert main(["show", run["run_id"], *where]) == 0
    assert "tap element='Save'" in capsys.readouterr().out
    assert main(["show", "nope", *where]) == 2


def test_cli_does_not_load_device_or_server_libraries():
    code = (
        "import sys, droidtape.cli; "
        "sys.exit(any(m in sys.modules for m in ('mcp', 'uiautomator2')))"
    )
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0


KEYBOARD = (
    '<node package="keys" bounds="{}"><node package="keys" class="T" text="Abebe"'
    ' clickable="true" bounds="[0,800][240,880]"/><node package="keys" class="V"'
    ' bounds="[0,880][720,1400]"/></node>'
)


@pytest.mark.parametrize("bounds", ["[0,800][720,1400]", "[0,0][720,1480]"])  # some are see-through
def test_keyboard_suggestions_never_reach_agent_or_recording(tmp_path, bounds):
    device = SimulatedDevice(f"<h>{APP}{KEYBOARD.format(bounds)}</h>")
    results, [run] = drive(tmp_path, [("observe", {}), ("press_key", {"key": "enter"})], device)
    shown = "".join(c.text for r in results for c in r.content if c.type == "text")
    assert "mine" in shown and "Abebe" not in shown and "keyboard is open" in shown
    folder = tmp_path / "runs" / run["run_id"]
    saved = b"".join(p.read_bytes() for p in folder.rglob("*") if p.is_file())
    assert b"mine" in saved and b"Abebe" not in saved
    screens = [p.read_bytes() for p in folder.glob("screens/*")]
    for screen in [*screens, base64.b64decode(results[0].content[1].data)]:
        image = Image.open(io.BytesIO(screen)).convert("L")
        above, keys = (image.getpixel((36, round(148 * y / 1480))) for y in (700, 1100))
        assert above > 225 and keys < 30


def test_keyboard_stays_covered_while_the_screen_cannot_be_read():
    keyboard = KeyboardFilter()
    opened, closed = f"<h>{APP}{KEYBOARD.format('[0,800][720,1400]')}</h>", f"<h>{APP}</h>"
    for tree, covered in (
        (None, False),
        (opened, True),
        (None, True),
        ("<cut", True),
        (closed, False),
        (None, False),
    ):
        _, screenshot = keyboard.apply(tree, JPEG, "keys", 720, 1480)
        assert (screenshot != JPEG) == covered
    assert keyboard.apply(opened, JPEG, "", 720, 1480) == (opened, JPEG)  # unknown keyboard


SERVE = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[2])
from simulated import SimulatedDevice
from droidtape import android, cli
android.list_devices = lambda: []
android.select_device = lambda *_: "sim"
android.AndroidDevice = lambda _: SimulatedDevice()
cli.main(["serve", "--runs-dir", sys.argv[1]])
"""


@pytest.mark.parametrize("name", ["SIGTERM", "SIGINT"])
def test_run_is_closed_when_droidtape_is_told_to_stop(tmp_path, name):
    server = subprocess.Popen(
        [sys.executable, "-c", SERVE, tmp_path, Path(__file__).parent],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )

    def send(**message):
        server.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")
        server.stdin.flush()
        return server.stdout.readline() if "id" in message else None

    try:
        send(
            id=1,
            method="initialize",
            params={
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        )
        send(method="notifications/initialized")
        assert b"Started run" in send(
            id=2, method="tools/call", params={"name": "start_run", "arguments": {"task": "t"}}
        )
        server.send_signal(getattr(signal, name))
        server.wait(10)
    finally:
        server.kill()
        server.communicate()
    [path] = list_runs(tmp_path)
    assert load_run(path)["status"] == "aborted"

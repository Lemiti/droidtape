from simulated import SimulatedDevice
from test_droidtape import drive

from droidtape.policy import AppPolicy

WINDOW = '<node package="{}" bounds="[0,{}][720,{}]">'
WINDOW += '<node text="{}" bounds="[0,{}][90,{}]"/></node>'


def window(package, top, bottom, text):
    return WINDOW.format(package, top, bottom, text, top, top + 50)


def test_names_and_patterns():
    policy = AppPolicy(["com.android.settings*", "com.example"])
    assert policy.allows("com.android.settings.intelligence") and policy.allows("com.example")
    assert not policy.allows("com.example.other") and not policy.allows("")
    assert AppPolicy().allows("anything")


def test_other_apps_are_blocked_and_hidden(tmp_path):
    device = SimulatedDevice(f"<h>{window('com.example', 0, 1480, 'mine')}</h>")

    def switch():
        device.app = "com.bank"
        device.tree = f"<h>{window('com.bank', 0, 1480, 'balance')}</h>"

    results, [run] = drive(
        tmp_path,
        [
            ("observe", {}),
            ("launch_app", {"package": "com.bank"}),
            ("tap", {"element": 1}),
            switch,
            ("tap", {"x": 5, "y": 5}),
            ("type_text", {"text": "hi"}),
            ("press_key", {"key": "enter"}),
            ("swipe", {"x1": 1, "y1": 1, "x2": 2, "y2": 2}),
            ("observe", {}),
            ("wait", {"seconds": 0}),
            ("press_key", {"key": "back"}),
            ("launch_app", {"package": "com.example"}),
        ],
        device,
        apps=["com.example"],
    )
    assert [r.is_error for r in results] == [
        False,
        True,
        False,
        True,
        True,
        True,
        True,
        False,
        False,
        False,
        False,
    ]
    assert "com.bank is not an allowed app" in results[1].content[0].text
    assert "screen is hidden" in results[7].content[0].text and len(results[7].content) == 1
    acted = [c for c in device.calls if c[0] != "screen_state"]
    assert acted == [("tap", 45, 25), ("press_key", "back"), ("launch_app", "com.example")]
    shown = "".join(c.text for r in results for c in r.content if c.type == "text")
    saved = b"".join(p.read_bytes() for p in (tmp_path / "runs").rglob("*") if p.is_file())
    assert "balance" not in shown and b"balance" not in saved
    assert sum(s["action"]["blocked"] for s in run["steps"] if s["action"]) == 5
    assert run["allowed_apps"] == ["com.example"]


def test_another_app_on_top_is_hidden_but_a_keyboard_does_not_block(tmp_path):
    mine = window("com.example", 0, 1480, "mine")
    keyboard = SimulatedDevice(f"<h>{mine}{window('keys', 900, 1480, 'q')}</h>")
    results, _ = drive(
        tmp_path / "a",
        [("observe", {}), ("tap", {"x": 5, "y": 950})],
        keyboard,
        apps=["com.example"],
    )
    assert "'mine'" in results[0].content[0].text and not results[1].is_error
    popup = SimulatedDevice(f"<h>{mine}{window('com.chat', 900, 1200, 'secret')}</h>")
    results, _ = drive(
        tmp_path / "b", [("observe", {}), ("tap", {"x": 5, "y": 950})], popup, apps=["com.example"]
    )
    assert "secret" not in results[0].content[0].text and results[1].is_error


def test_run_continues_after_the_device_comes_back(tmp_path):
    device = SimulatedDevice()
    results, runs = drive(
        tmp_path,
        [
            ("start_run", {"task": "long task", "agent": "a"}),
            ("observe", {}),
            lambda: setattr(device, "connected", False),
            ("observe", {}),
            ("end_run", {"outcome": "failure"}),
            lambda: setattr(device, "connected", True),
            ("observe", {}),
            ("end_run", {"outcome": "success"}),
            ("observe", {}),
        ],
        device,
    )
    assert "disconnected" in results[3].content[0].text
    first, second, third = sorted(runs, key=lambda r: r["started"])
    assert (first["status"], first["continues"]) == ("errored", None)
    assert (second["task"], second["continues"]) == ("long task", first["run_id"])
    assert second["metadata"]["agent"] == "a" and second["outcome"] == "success"
    assert (third["task"], third["continues"]) == ("", None)


def test_unreadable_screen_is_hidden_when_apps_are_limited(tmp_path):
    device = SimulatedDevice(None)
    results, _ = drive(
        tmp_path,
        [("observe", {}), ("tap", {"x": 5, "y": 5}), ("press_key", {"key": "back"})],
        device,
        apps=["com.example"],
    )
    assert len(results[0].content) == 1 and "hidden" in results[0].content[0].text
    assert results[1].is_error and not results[2].is_error
    assert not list((tmp_path / "runs").rglob("*.jpg"))

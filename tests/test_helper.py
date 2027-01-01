import socket
from unittest.mock import MagicMock

import adbutils
import pytest

from droidtape import helper
from droidtape.helper import KeyedDevice


@pytest.mark.parametrize(
    ("network", "address", "expected"),
    [
        (adbutils.Network.TCP, 9, b"secret"),
        (adbutils.Network.TCP, 10, b""),
        (adbutils.Network.LOCAL_ABSTRACT, "9", b""),
    ],
)
def test_key_is_sent_first_and_only_to_the_helper(monkeypatch, network, address, expected):
    ours, theirs = socket.socketpair()
    monkeypatch.setattr(adbutils.AdbDevice, "create_connection", lambda *args: ours)
    device = KeyedDevice.wrap(object.__new__(adbutils.AdbDevice), 9, "secret")
    device.create_connection(network, address).close()
    assert theirs.recv(100) == expected
    theirs.close()


@pytest.mark.parametrize("failures, works", [(2, True), (3, False)])
def test_helper_start_is_retried(monkeypatch, failures, works):
    launches = []

    class Process:
        def kill(self):
            pass

    def launch(self, dev):
        launches.append(dev)
        return Process()

    def wait_ready(self, dev):
        if len(launches) <= failures:
            raise helper.LaunchUiAutomationError("server quit")

    monkeypatch.setattr(helper.PrivateDevice, "_check_alive", lambda self, dev: False)
    monkeypatch.setattr(helper.PrivateDevice, "_setup_apk", lambda self, dev: None)
    monkeypatch.setattr(helper.PrivateDevice, "_launch", launch)
    monkeypatch.setattr(helper.PrivateDevice, "_wait_ready", wait_ready)
    monkeypatch.setattr(helper.time, "sleep", lambda seconds: None)
    device = object.__new__(helper.PrivateDevice)
    device._dev, device._process = MagicMock(), None
    if works:
        device._start_uiautomator()
    else:
        with pytest.raises(helper.LaunchUiAutomationError):
            device._start_uiautomator()
    assert len(launches) == 3


def test_typing_never_installs_a_keyboard(monkeypatch):
    def refuse(self, *args):
        raise AssertionError("tried to use another keyboard")

    for name in ("set_input_ime", "_setup_ime"):
        monkeypatch.setattr(helper.PrivateDevice, name, refuse)
    monkeypatch.setattr(helper.PrivateDevice, "is_input_ime_installed", lambda self: True)
    typed = []
    monkeypatch.setattr(helper.uiautomator2._Device, "send_keys", lambda self, t: typed.append(t))
    object.__new__(helper.PrivateDevice).send_keys("hi")
    assert typed == ["hi"]

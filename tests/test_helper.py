import socket

import adbutils
import pytest

from droidtape.helper import KeyedDevice


@pytest.mark.parametrize(
    ("network", "address", "expected"),
    [(adbutils.Network.TCP, 9, b"secret"), (adbutils.Network.TCP, 10, b""),
     (adbutils.Network.LOCAL_ABSTRACT, "9", b"")],
)
def test_key_is_sent_first_and_only_to_the_helper(monkeypatch, network, address, expected):
    ours, theirs = socket.socketpair()
    monkeypatch.setattr(adbutils.AdbDevice, "create_connection", lambda *args: ours)
    device = KeyedDevice.wrap(object.__new__(adbutils.AdbDevice), 9, "secret")
    device.create_connection(network, address).close()
    assert theirs.recv(100) == expected
    theirs.close()

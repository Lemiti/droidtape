"""Runs the uiautomator2 helper so that only this process can use it (OI-25).

uiautomator2 starts its server listening on every network interface of the device, open to
anyone. `launcher.jar`, built from `helper/`, starts the same server on the device's loopback
address and drops connections that do not begin with a secret key. This module starts that
launcher and sends the key. It overrides uiautomator2 internals, so the dependency is pinned
to one minor version.
"""

import logging
import secrets
import time
from importlib.resources import files

import adbutils
import uiautomator2
from uiautomator2.core import MockAdbProcess
from uiautomator2.exceptions import LaunchUiAutomationError

log = logging.getLogger(__name__)

ATTEMPTS = 3  # the helper sometimes quits at startup, cause unknown (OI-26)
LAUNCHER = "/data/local/tmp/droidtape-launcher.jar"


class KeyedDevice(adbutils.AdbDevice):
    """An adb device that introduces itself to the helper with the key."""

    helper_port = 0
    helper_key = ""

    @classmethod
    def wrap(cls, device: adbutils.AdbDevice, port: int, key: str) -> "KeyedDevice":
        keyed = object.__new__(cls)
        keyed.__dict__.update(device.__dict__, helper_port=port, helper_key=key)
        return keyed

    def create_connection(self, network, address):
        connection = super().create_connection(network, address)
        if network == adbutils.Network.TCP and address == self.helper_port:
            connection.sendall(self.helper_key.encode("ascii"))
        return connection


class PrivateDevice(uiautomator2.Device):
    _process: MockAdbProcess | None

    def __init__(self, serial: str):
        # A fresh port as well as key, so nothing left on the usual port is mistaken for ours.
        self._port = 20000 + secrets.randbelow(20000)
        self._key = secrets.token_hex(32)
        super().__init__(self._keyed(adbutils.adb.device(serial)), port=self._port)

    def _keyed(self, device: adbutils.AdbDevice) -> KeyedDevice:
        return KeyedDevice.wrap(device, self._port, self._key)

    def _reconnect_device(self, force: bool = False) -> adbutils.AdbDevice:
        return self._keyed(super()._reconnect_device(force))

    def send_keys(self, text: str) -> None:
        # The usual method installs a keyboard app and switches to it if pasting fails.
        uiautomator2._Device.send_keys(self, text)

    def _start_uiautomator(self, dev=None) -> None:
        dev = dev or self._dev
        if self._process and self._process.pool() is not None:
            self._process = None
        if self._check_alive(dev):
            return
        self._setup_apk(dev)
        launcher = files(__package__).joinpath("assets/launcher.jar").read_bytes()
        dev.sync.push(launcher, LAUNCHER, mode=0o644, check=True)
        for attempt in range(1, ATTEMPTS + 1):
            self._process = self._launch(dev)
            try:
                return self._wait_ready(dev=dev)
            except LaunchUiAutomationError as e:
                self._process.kill()
                self._process = None
                if attempt == ATTEMPTS:
                    raise
                log.warning("The on-device helper did not start, trying again: %s", e)
                time.sleep(1)

    def _launch(self, dev) -> MockAdbProcess:
        # The key goes in the environment, which other apps on the device cannot read.
        connection = dev.shell(
            f"DROIDTAPE_KEY={self._key} CLASSPATH='{self._apk_path}:{LAUNCHER}' "
            f"exec app_process / dev.droidtape.Launcher {self._port}",
            stream=True,
        )
        connection.conn.settimeout(None)
        return MockAdbProcess(connection)

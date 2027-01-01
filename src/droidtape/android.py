"""Android device access through adb and the uiautomator2 on-device helper (ADR-0004)."""

import base64
import functools
import logging
import subprocess

from .device import KEYS, DeviceDisconnected, DeviceError, DeviceInfo, ScreenState

log = logging.getLogger(__name__)


def _adb(*args: str, timeout: float = 20) -> str:
    try:
        result = subprocess.run(["adb", *args], capture_output=True, timeout=timeout)
    except FileNotFoundError:
        raise DeviceError(
            "adb was not found. Install Android SDK platform-tools and add it to your PATH."
        ) from None
    except subprocess.TimeoutExpired:
        raise DeviceError("adb did not respond. Check the cable, then run: adb devices") from None
    if result.returncode != 0:
        raise DeviceError(f"adb failed: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout.decode(errors="replace")


def list_devices() -> list[dict[str, str]]:
    """Return attached devices as serial and state; ready ones also get model and version."""
    devices = []
    for line in _adb("devices").splitlines()[1:]:
        serial, _, state = line.partition("\t")
        if not state:
            continue
        device = {"serial": serial, "state": state.strip(), "model": "", "android_version": ""}
        if device["state"] == "device":
            info = _read_info(serial)
            device.update(model=info.model, android_version=info.android_version)
        devices.append(device)
    return devices


def _read_info(serial: str) -> DeviceInfo:
    names = ("ro.product.model", "ro.build.version.release", "ro.build.version.sdk")
    output = _adb("-s", serial, "shell", "; ".join(f"getprop {n}" for n in names))
    model, version, sdk = [line.strip() for line in output.splitlines()][:3]
    return DeviceInfo(serial, model, version, int(sdk))


def select_device(requested: str | None, devices: list[dict[str, str]]) -> str:
    """Pick the device to use, refusing to guess between several (FR-DEV-002)."""
    if requested:
        devices = [d for d in devices if d["serial"] == requested]
        if not devices:
            raise DeviceError(f"Device {requested} is not connected. Run: droidtape devices")
    if not devices:
        raise DeviceError(
            "No Android device found. Connect one, turn on USB debugging, "
            "then run: droidtape devices"
        )
    if len(devices) > 1:
        serials = ", ".join(d["serial"] for d in devices)
        raise DeviceError(f"Several devices are connected ({serials}). Choose one with --device.")
    if devices[0]["state"] != "device":
        raise DeviceError(
            f"Device {devices[0]['serial']} is {devices[0]['state']}. "
            "Unlock it and accept the USB debugging prompt."
        )
    return devices[0]["serial"]


def _device_call(method):
    """Turn helper and adb failures into DeviceError, noticing lost devices."""

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except DeviceError as e:
            error = e
        except Exception as e:
            error = DeviceError(f"{method.__name__} failed: {e}")
            error.__cause__ = e
        if not self.is_connected():
            raise DeviceDisconnected(
                f"Device {self.serial} disconnected. Reconnect it and try again."
            ) from error
        raise error

    return wrapper


class AndroidDevice:
    def __init__(self, serial: str):
        from .helper import PrivateDevice  # slow to import, so only when a device is used

        self.serial = serial
        self._info = _read_info(serial)
        try:
            self._u2 = PrivateDevice(serial)
            self._u2.info  # noqa: B018 - starts the helper
        except Exception as e:
            raise DeviceError(f"Could not start the on-device helper on {serial}: {e}") from e

    def is_connected(self) -> bool:
        try:
            return _adb("-s", self.serial, "get-state", timeout=5).strip() == "device"
        except DeviceError:
            return False

    def info(self) -> DeviceInfo:
        return self._info

    @_device_call
    def keyboard(self) -> str:
        output = _adb("-s", self.serial, "shell", "settings get secure default_input_method")
        package, separator, _ = output.strip().partition("/")
        return package if separator else ""

    @_device_call
    def screen_state(self) -> ScreenState:
        info = self._u2.info
        return ScreenState(
            app=info.get("currentPackageName") or "",
            width=info["displayWidth"],
            height=info["displayHeight"],
            rotation=info["displayRotation"],
        )

    @_device_call
    def screenshot(self) -> bytes:
        data = self._u2.jsonrpc.takeScreenshot(1, 80)
        if not data:
            raise DeviceError("The device returned no screenshot. The app may block screenshots.")
        return base64.b64decode(data)

    @_device_call
    def ui_tree(self) -> str | None:
        try:
            xml = self._u2.dump_hierarchy()
        except Exception as e:
            log.warning("UI tree unavailable: %s", e)
            if not self.is_connected():
                raise
            return None
        return xml if "<node" in xml else None

    @_device_call
    def tap(self, x: int, y: int) -> None:
        self._u2.click(x, y)

    @_device_call
    def long_press(self, x: int, y: int) -> None:
        self._u2.long_click(x, y, 0.8)

    @_device_call
    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration: float) -> None:
        self._u2.swipe(x1, y1, x2, y2, duration)

    @_device_call
    def type_text(self, text: str) -> None:
        if not self._u2(focused=True).exists:
            raise DeviceError("No text field is focused. Tap one first.")
        self._u2.send_keys(text)

    @_device_call
    def press_key(self, key: str) -> None:
        self._u2.press(KEYS[key])

    @_device_call
    def launch_app(self, package: str) -> None:
        resolved = (
            self._u2.shell(
                [
                    "cmd",
                    "package",
                    "resolve-activity",
                    "--brief",
                    "-a",
                    "android.intent.action.MAIN",
                    "-c",
                    "android.intent.category.LAUNCHER",
                    package,
                ]
            )
            .output.strip()
            .splitlines()
        )
        if not resolved or not resolved[-1].startswith(f"{package}/"):
            raise DeviceError(f"No launchable app with package name {package!r} is installed.")
        result = self._u2.shell(["am", "start", "-n", resolved[-1].strip()])
        if result.exit_code != 0 or "Error" in result.output:
            raise DeviceError(f"Could not launch {package}: {result.output.strip()}")

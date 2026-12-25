"""A simulated phone, so tests need no hardware (NFR-OSS-004)."""

import io

from PIL import Image

from droidtape.device import DeviceDisconnected, DeviceInfo, ScreenState

TREE = """<hierarchy rotation="0">
<node class="android.widget.FrameLayout" bounds="[0,0][720,1480]" enabled="true">
<node class="android.widget.Button" text="Save" resource-id="app:id/save" clickable="true"
 enabled="true" bounds="[100,200][300,280]"/>
<node class="android.widget.EditText" content-desc="Name" clickable="true" focused="true"
 enabled="false" bounds="[0,300][720,400]"/>
<node class="android.widget.TextView" text="hidden" bounds="[0,0][0,0]"/>
</node></hierarchy>"""


def white_screen(width=72, height=148):
    output = io.BytesIO()
    Image.new("RGB", (width, height), "white").save(output, "JPEG")
    return output.getvalue()


JPEG = white_screen()


class SimulatedDevice:
    def __init__(self, tree=TREE):
        self.tree = tree
        self.calls = []
        self.connected = True
        self.app = "com.example"

    def _do(self, *call):
        if not self.connected:
            raise DeviceDisconnected("Device sim disconnected.")
        self.calls.append(call)

    def info(self):
        return DeviceInfo("sim", "Simulated", "9", 28)

    def keyboard(self):
        return "keys"

    def screen_state(self):
        self._do("screen_state")
        return ScreenState(self.app, 720, 1480, 0)

    def screenshot(self):
        return JPEG

    def ui_tree(self):
        return self.tree

    def tap(self, x, y):
        self._do("tap", x, y)

    def long_press(self, x, y):
        self._do("long_press", x, y)

    def swipe(self, x1, y1, x2, y2, duration):
        self._do("swipe", x1, y1, x2, y2, duration)

    def type_text(self, text):
        self._do("type_text", text)

    def press_key(self, key):
        self._do("press_key", key)

    def launch_app(self, package):
        self._do("launch_app", package)

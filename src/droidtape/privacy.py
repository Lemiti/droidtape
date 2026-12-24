"""Keep the status bar, which names who sent notifications, away from agents and recordings."""

import io
import xml.etree.ElementTree as ET

SYSTEM_UI = "com.android.systemui"
_MAX_BAR = 0.4  # system windows taller than this share of the screen are content, not bars
_UNKNOWN_BAR = 0.05  # share of the screen to cover when the status bar cannot be measured


class StatusBarFilter:
    """Removes system bars and notification pop-ups that sit on top of an app.

    A notification shade the agent opened fills the screen, so it is left alone.
    """

    def __init__(self) -> None:
        self._last_height: int | None = None

    def apply(
        self, tree: str | None, screenshot: bytes | None, width: int, height: int
    ) -> tuple[str | None, bytes | None]:
        cover = None
        if tree is not None:
            try:
                tree, cover = self._strip(tree, height)
            except ET.ParseError:
                tree = None
        if cover is None:
            cover = self._last_height or round(height * _UNKNOWN_BAR)
        if screenshot is not None and cover:
            screenshot = _cover_top(screenshot, cover / height)
        return tree, screenshot

    def _strip(self, tree: str, height: int) -> tuple[str, int]:
        """Return the tree without bars, and how many pixels to cover at the top."""
        root = ET.fromstring(tree)
        windows = list(root)
        if all(w.get("package") == SYSTEM_UI for w in windows):
            return tree, 0
        cover = 0
        for window in windows:
            if window.get("package") != SYSTEM_UI:
                continue
            top, bottom = _vertical(window)
            if bottom - top > height * _MAX_BAR:
                continue
            root.remove(window)
            if bottom < height * 0.9:  # the navigation bar shows nothing private
                cover = max(cover, bottom)
        if cover:
            self._last_height = cover
        return ET.tostring(root, encoding="unicode"), cover


def _vertical(node: ET.Element) -> tuple[int, int]:
    first, _, second = node.get("bounds", "[0,0][0,0]").partition("][")
    return int(first.rsplit(",", 1)[1]), int(second.rstrip("]").rsplit(",", 1)[1])


def _cover_top(jpeg: bytes, share: float) -> bytes:
    from PIL import Image

    with Image.open(io.BytesIO(jpeg)) as image:
        image.paste((0, 0, 0), (0, 0, image.width, min(image.height, round(image.height * share))))
        output = io.BytesIO()
        image.save(output, "JPEG", quality=85)
    return output.getvalue()

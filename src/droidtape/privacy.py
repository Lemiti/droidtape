"""Keep private parts of the screen away from agents and recordings.

The status bar names who sent notifications. The keyboard suggests words and clipboard text that
the owner of the phone used before.
"""

import io
import xml.etree.ElementTree as ET

from .device import parse_bounds

SYSTEM_UI = "com.android.systemui"
_MAX_BAR = 0.4  # system windows taller than this share of the screen are content, not bars
_UNKNOWN_BAR = 0.05  # share of the screen to cover when the status bar cannot be measured
_TALL = 0.6  # keyboard windows taller than this share of the screen may be mostly see-through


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
            screenshot = _cover(screenshot, (0, 0, 1, cover / height))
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


class KeyboardFilter:
    """Removes the on-screen keyboard. Agents type with type_text, so they do not need it."""

    def __init__(self) -> None:
        self._last: tuple[float, ...] | None = None  # where it was when last seen, as shares

    @property
    def is_open(self) -> bool:
        return self._last is not None

    def apply(
        self, tree: str | None, screenshot: bytes | None, package: str, width: int, height: int
    ) -> tuple[str | None, bytes | None]:
        try:
            root = ET.fromstring(tree or "")
        except ET.ParseError:
            root = None  # unreadable, so assume the keyboard is still where it was
        if root is not None:
            keyboards = [w for w in root if package and w.get("package") == package]
            boxes = [box for w in keyboards for box in _visible(w, height)]
            self._last = None
            if boxes:
                left, top, right, bottom = zip(*boxes, strict=True)
                self._last = (
                    min(left) / width,
                    min(top) / height,
                    max(right) / width,
                    max(bottom) / height,
                )
            for window in keyboards:
                root.remove(window)
            if keyboards:
                tree = ET.tostring(root, encoding="unicode")
        if screenshot is not None and self._last:
            screenshot = _cover(screenshot, self._last)
        return tree, screenshot


def _visible(window: ET.Element, height: int) -> list[tuple[int, int, int, int]]:
    """Return the areas a keyboard window really covers."""
    whole = parse_bounds(window.get("bounds", ""))
    if whole and whole[3] - whole[1] <= height * _TALL:
        return [whole]
    parts = [parse_bounds(n.get("bounds", "")) for n in window.iter("node") if not len(n)]
    return [p for p in parts if p and p[2] > p[0] and p[3] > p[1]]


def _vertical(node: ET.Element) -> tuple[int, int]:
    first, _, second = node.get("bounds", "[0,0][0,0]").partition("][")
    return int(first.rsplit(",", 1)[1]), int(second.rstrip("]").rsplit(",", 1)[1])


def _cover(jpeg: bytes, area: tuple[float, ...]) -> bytes:
    """Black out an area given as shares of the width and height."""
    from PIL import Image

    with Image.open(io.BytesIO(jpeg)) as image:
        left, top, right, bottom = (
            min(size, max(0, round(size * share)))
            for size, share in zip((image.width, image.height) * 2, area, strict=True)
        )
        image.paste((0, 0, 0), (left, top, right, bottom))
        output = io.BytesIO()
        image.save(output, "JPEG", quality=85)
    return output.getvalue()

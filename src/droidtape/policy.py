"""Which apps an agent may see and use (FR-DEV-008)."""

import xml.etree.ElementTree as ET
from fnmatch import fnmatchcase

from .device import parse_bounds
from .privacy import SYSTEM_UI

UNKNOWN = "An app that could not be identified"


class AppPolicy:
    """Allows the named packages, or every app if none are named.

    A name may use `*`, for example `com.android.settings*`.
    """

    def __init__(self, allowed: list[str] | None = None):
        self.allowed = list(allowed or [])

    def allows(self, package: str) -> bool:
        return not self.allowed or any(fnmatchcase(package, name) for name in self.allowed)

    def describe(self) -> str:
        return ", ".join(self.allowed)

    def blocked_window(
        self, tree: str | None, keyboard: str, point: tuple[int, int] | None = None
    ) -> str | None:
        """Return the package of a window that is not allowed, if any.

        With a point, only windows covering it count. The keyboard and system bars belong to
        no app and are ignored here; a system screen in front, such as the notification shade,
        is caught by checking the app in front. Without a readable tree there is no telling what
        is on top, so that counts as not allowed.
        """
        if not self.allowed:
            return None
        try:
            windows = list(ET.fromstring(tree or ""))
        except ET.ParseError:
            return UNKNOWN
        for window in windows:
            package = window.get("package", "")
            if package in ("", SYSTEM_UI, keyboard) or self.allows(package):
                continue
            bounds = parse_bounds(window.get("bounds", ""))
            if point and bounds:
                left, top, right, bottom = bounds
                if not (left <= point[0] < right and top <= point[1] < bottom):
                    continue
            return package
        return None

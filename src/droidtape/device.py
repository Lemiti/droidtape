"""What droidtape needs from a device, independent of how it is reached."""

import re
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict, deque
from collections.abc import Iterable
from dataclasses import asdict, dataclass, replace
from typing import Protocol

KEYS = {"back": 4, "home": 3, "enter": 66}


class DeviceError(Exception):
    """A device operation failed. The message says what failed and what to do."""


class DeviceDisconnected(DeviceError):
    """The device is no longer reachable."""


@dataclass(frozen=True)
class DeviceInfo:
    serial: str
    model: str
    android_version: str
    sdk: int


@dataclass(frozen=True)
class ScreenState:
    app: str
    width: int
    height: int
    rotation: int


@dataclass(frozen=True)
class Element:
    ref: int
    type: str
    text: str
    description: str
    resource_id: str
    bounds: tuple[int, int, int, int]
    states: tuple[str, ...]
    label: str = ""  # text inside a clickable element that has none of its own
    context: str = ""  # its app and, in a dialog, what the dialog says

    @property
    def center(self) -> tuple[int, int]:
        left, top, right, bottom = self.bounds
        return (left + right) // 2, (top + bottom) // 2

    def is_same_target(self, other: "Element") -> bool:
        """Whether this is the same thing in the same place, whatever its ref."""
        return self.identity == other.identity

    @property
    def identity(self) -> tuple:
        return (
            self.type,
            self.text,
            self.description,
            self.resource_id,
            self.bounds,
            self.label,
            "checked" in self.states,
            self.context,
        )

    def to_dict(self) -> dict:
        fields = asdict(self)
        del fields["context"]  # only used to tell elements apart
        return fields

    def describe(self) -> str:
        parts = [f"[{self.ref}]", self.type]
        if self.text:
            parts.append(f"text={self.text!r}")
        if self.description:
            parts.append(f"desc={self.description!r}")
        if self.label:
            parts.append(f"contains={self.label!r}")
        if self.resource_id:
            parts.append(f"id={self.resource_id}")
        parts.append("({},{})-({},{})".format(*self.bounds))
        return " ".join([*parts, *self.states])


class Device(Protocol):
    def info(self) -> DeviceInfo: ...
    def keyboard(self) -> str:
        """Return the package name of the on-screen keyboard, or an empty string."""
        ...

    def screen_state(self) -> ScreenState: ...
    def screenshot(self) -> bytes:
        """Return the screen as JPEG."""
        ...

    def ui_tree(self) -> str | None:
        """Return the UI hierarchy as XML, or None if it is unavailable."""
        ...

    def tap(self, x: int, y: int) -> None: ...
    def long_press(self, x: int, y: int) -> None: ...
    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration: float) -> None: ...
    def type_text(self, text: str) -> None: ...
    def press_key(self, key: str) -> None: ...
    def launch_app(self, package: str) -> None: ...


def is_same_screen(old: Iterable[Element], new: Iterable[Element]) -> bool:
    """Whether at least half of the smaller screen is also on the other one.

    "Next" may sit in the same place on two pages without being the same button.
    """
    before, after = Counter(e.identity for e in old), Counter(e.identity for e in new)
    return 2 * (before & after).total() >= min(before.total(), after.total())


class RefKeeper:
    """Gives elements refs that stay theirs from look to look and are never reused.

    Agents send several actions at once, so a ref must not come to mean a different element
    when something else appears on the screen.
    """

    def __init__(self) -> None:
        self._last: list[Element] = []
        self._next = 1

    def assign(self, elements: list[Element]) -> list[Element]:
        known: defaultdict[tuple, deque[int]] = defaultdict(deque)
        for element in self._last if is_same_screen(self._last, elements) else ():
            known[element.identity].append(element.ref)
        assigned = []
        for element in elements:
            refs = known[element.identity]
            if refs:
                ref = refs.popleft()
            else:
                ref, self._next = self._next, self._next + 1
            assigned.append(replace(element, ref=ref))
        if assigned:
            self._last = assigned
        return assigned


_BOUNDS = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")
_INTERACTIVE = ("clickable", "long-clickable", "scrollable", "checkable")
_DIALOG = 0.8  # app windows shorter than this share of the screen are dialogs
_STATES = (*_INTERACTIVE, "checked", "selected", "focused", "password")


def parse_bounds(value: str) -> tuple[int, int, int, int] | None:
    match = _BOUNDS.fullmatch(value)
    if not match:
        return None
    left, top, right, bottom = map(int, match.groups())
    return left, top, right, bottom


def windows(xml: str | None) -> list[tuple[str, str]] | None:
    """Return the package and bounds of each window, or None if they cannot be read."""
    try:
        return [(w.get("package", ""), w.get("bounds", "")) for w in ET.fromstring(xml or "")]
    except ET.ParseError:
        return None


def _context(window: ET.Element, screen_height: int, keyboard: str) -> str:
    package, bounds = window.get("package", ""), parse_bounds(window.get("bounds", ""))
    if not bounds or package == keyboard or bounds[3] - bounds[1] >= _DIALOG * screen_height:
        return package
    says = (
        n.get("text") or n.get("content-desc")
        for n in window.iter("node")
        if n.get("clickable") != "true"
    )
    return "\n".join([package, *(s for s in says if s)])


def parse_elements(xml: str | None, screen_height: int = 0, keyboard: str = "") -> list[Element]:
    """Return the elements an agent could read or act on, numbered in document order.

    The screen height and keyboard package are needed to tell dialogs apart.
    """
    if not xml:
        return []
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return []
    elements: list[Element] = []
    contexts: dict[ET.Element, str] = {}
    for window in root:
        contexts.update(
            dict.fromkeys(window.iter("node"), _context(window, screen_height, keyboard))
        )
    for node in root.iter("node"):
        bounds = parse_bounds(node.get("bounds", ""))
        if not bounds:
            continue
        left, top, right, bottom = bounds
        text, description = node.get("text", ""), node.get("content-desc", "")
        interactive = any(node.get(s) == "true" for s in _INTERACTIVE)
        if right <= left or bottom <= top or not (text or description or interactive):
            continue
        states = [s for s in _STATES if node.get(s) == "true"]
        if node.get("enabled") == "false":
            states.append("disabled")
        label = ""
        if node.get("clickable") == "true" and not (text or description):
            inner = (n.get("text") or n.get("content-desc") for n in node.iter("node"))
            label = ", ".join(t for t in inner if t)[:80]
        elements.append(
            Element(
                ref=len(elements) + 1,
                type=node.get("class", "").rsplit(".", 1)[-1],
                text=text,
                description=description,
                resource_id=node.get("resource-id", ""),
                bounds=bounds,
                states=tuple(states),
                label=label,
                context=contexts.get(node, ""),
            )
        )
    return elements

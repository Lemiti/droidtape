"""Waiting for the screen to react to an action and stop changing."""

import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass

_COMPARED = (
    "class",
    "package",
    "text",
    "content-desc",
    "resource-id",
    "bounds",
    "checked",
    "selected",
    "focused",
    "enabled",
)


@dataclass(frozen=True)
class SettlePolicy:
    reaction: float = 1.0  # how long an action may take to have a visible effect
    limit: float = 4.0  # give up on a screen that keeps changing
    interval: float = 0.1  # pause between checks
    system_only: float = 2.0  # how long only system UI must show before it is believed


@dataclass(frozen=True)
class Settled:
    changed: bool | None  # None: could not tell, because there is no UI tree
    stable: bool
    duration: float

    def describe(self) -> str:
        if self.changed is None:
            return "Could not tell whether the screen changed."
        if not self.changed:
            return f"No lasting change within {self.duration:.1f} s."
        if not self.stable:
            return f"The screen changed and was still changing after {self.duration:.1f} s."
        return "The screen changed."


def fingerprint(xml: str | None) -> tuple | None:
    """Reduce a UI tree to what matters for comparison.

    The status bar is left out, unless only system UI is showing (e.g. the notification shade).
    """
    if not xml:
        return None
    try:
        nodes = ET.fromstring(xml).iter("node")
    except ET.ParseError:
        return None
    everything = tuple(tuple(node.get(name) for name in _COMPARED) for node in nodes)
    return tuple(n for n in everything if not _is_system(n)) or everything


def _is_system(node: tuple) -> bool:
    return node[_COMPARED.index("package")] == "com.android.systemui"


def wait_until_settled(
    read_tree: Callable[[], str | None],
    before: tuple | None,
    policy: SettlePolicy,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[Settled, str | None]:
    """Wait until two readings in a row agree on a screen other than `before`.

    Also returns the last UI tree read.

    A screen that flickers and returns to `before` counts as unchanged. An app can drop out of
    the tree for a moment, so a screen of only system UI must last `system_only` seconds.
    """
    started = clock()
    previous = before
    while True:
        tree = read_tree()
        current = fingerprint(tree)
        elapsed = clock() - started
        if before is None or current is None:
            return Settled(None, False, elapsed), tree
        changed = current != before
        believable = elapsed >= policy.system_only or not all(map(_is_system, current))
        if changed and believable and current == previous:
            return Settled(True, True, elapsed), tree
        if elapsed >= (policy.limit if changed else policy.reaction):
            return Settled(changed, not changed, elapsed), tree
        previous = current
        sleep(policy.interval)

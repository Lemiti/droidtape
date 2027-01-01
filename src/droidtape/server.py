"""The MCP server agents connect to. Everything that crosses it is recorded."""

import functools
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Literal, NoReturn

import anyio
from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import __version__
from .device import (
    Device,
    DeviceDisconnected,
    DeviceError,
    Element,
    RefKeeper,
    ScreenState,
    is_same_screen,
    parse_elements,
    windows,
)
from .policy import AppPolicy
from .privacy import KeyboardFilter, StatusBarFilter
from .recording import Recorder
from .settle import SettlePolicy, fingerprint, wait_until_settled

INSTRUCTIONS = """\
Controls one Android device and records everything you do on it.
Call start_run with the task first, then repeat: observe, act. Call end_run when finished.
After each action, droidtape waits briefly for the screen to settle and returns the elements now on
it. An element keeps its ref, like [7], while it stays unchanged on screen, and refs are never
reused. If an element has moved or changed, using its old ref is refused: check the latest
elements, then try again.
Call observe when you need a screenshot, for example for content missing from the elements.
Slow content may still be loading, so wait if something is missing.
The status bar is normally hidden. Use press_key for back and home.
The on-screen keyboard is hidden and blacked out in screenshots. Use type_text instead.
You may be limited to certain apps. Other apps are hidden and cannot be used.
"""
KEYBOARD_OPEN = "The keyboard is open but hidden; use type_text, or press back to close it."
SAME_ELEMENTS = (
    "The elements and their refs are the same as before, so check that the action had an effect."
)
NO_TREE = "UI tree unavailable: observe, then use the screenshot and coordinates."
NO_SCREENSHOT = "Screenshot left out, because windows kept appearing or closing. Observe again."
MAX_WAIT = 30.0
CAPTURES = 3  # tries at a screenshot during which no window appears or closes


class Session:
    """One agent connection: a device, opened on first use, and the current run."""

    def __init__(
        self,
        open_device: Callable[[], Device],
        runs_dir: Path,
        save_screenshots: bool,
        settle: SettlePolicy | None = None,
        include_status_bar: bool = False,
        policy: AppPolicy | None = None,
    ):
        self._policy = policy or AppPolicy()
        self._keyboard = ""
        self._withheld = False  # whether the latest screen was hidden from the agent
        self._interrupted: Recorder | None = None  # the run a lost device cut short
        self._include_status_bar = include_status_bar
        self._status_bar = StatusBarFilter()
        self._keyboard_filter = KeyboardFilter()
        self._seen: tuple | None = None  # fingerprint of the screen the agent last saw
        self._screen: ScreenState | None = None
        self._refs = RefKeeper()
        self._lines: dict[int, str] = {}  # elements by ref, as last described to the agent
        self._settle = settle or SettlePolicy()
        self._open_device = open_device
        self._runs_dir = runs_dir
        self._save_screenshots = save_screenshots
        self._device: Device | None = None
        self._run: Recorder | None = None
        self._run_is_implicit = False
        self._elements: dict[int, Element] | None = None
        self._lock = threading.Lock()  # one device operation at a time

    def start_run(self, task: str, metadata: dict) -> str:
        with self._lock:
            self._end("aborted", reason="another run was started")
            self._interrupted = None
            return self._start(task, metadata, implicit=False).run_id

    def end_run(self, outcome: str, summary: str | None) -> str:
        with self._lock:
            if self._run is None:
                if self._interrupted is not None:
                    raise ToolError(
                        f"Run {self._interrupted.run_id} already ended, because the device "
                        "disconnected."
                    )
                raise ToolError("No run is in progress.")
            run_id = self._run.run_id
            self._end("completed", outcome=outcome, reason=summary)
            return run_id

    def close(self) -> None:
        with self._lock:
            if self._run_is_implicit:
                self._end("completed")
            else:
                self._end("aborted", reason="the agent disconnected without calling end_run")

    def observe(self, include_screenshot: bool) -> list:
        with self._lock:
            run, device = self._current_run(), self._connect()
            started = time.time()
            try:
                tree, screenshot = device.ui_tree(), None
                if include_screenshot:
                    tree, screenshot = self._capture(device, tree)
                screen, screenshot = self._look(run, device, started, tree, screenshot, shown=True)
            except DeviceError as e:
                self._fail(e)
            lines = [self._describe_screen(screen), *self._describe_elements(tree)]
            content: list = ["\n".join(lines)]
            if screenshot:
                content.append(Image(data=screenshot, format="jpeg"))
            elif include_screenshot and not self._withheld:
                content.append(NO_SCREENSHOT)
            return content

    def _capture(self, device, tree: str | None) -> tuple[str | None, bytes | None]:
        """Take a screenshot that shows the same windows as the UI tree.

        What to hide is worked out from the tree, so a pop-up that arrived or left in between
        would go unnoticed. Returns the latest tree, and no screenshot if windows keep changing.
        """
        for _ in range(CAPTURES):
            before, screenshot = windows(tree), device.screenshot()
            tree = device.ui_tree()
            if windows(tree) == before:
                return tree, screenshot
        return tree, None

    def _parse(self, tree: str | None) -> list[Element]:
        height = self._screen.height if self._screen else 0
        return parse_elements(tree, height, self._keyboard)

    def _look(self, run, device, started, tree, screenshot, shown):
        """Record the screen and work out the refs of its elements."""
        screen = device.screen_state()  # first, since a failure must not leave half a look behind
        self._seen, self._screen = fingerprint(tree), screen
        blocked = (
            screen.app
            if not self._policy.allows(screen.app)
            else self._policy.blocked_window(tree, self._keyboard)
        )
        self._withheld = bool(blocked)
        if blocked:
            tree = screenshot = None
        else:
            tree, screenshot = self._hide_private(tree, screenshot, screen)
        self._elements = {e.ref: e for e in self._refs.assign(self._parse(tree))}
        self._lines = {ref: e.describe() for ref, e in self._elements.items()}
        run.observation(
            started=started,
            screen=vars(screen),
            screenshot=screenshot,
            tree=tree,
            screenshot_shown=shown and screenshot is not None,
            withheld=self._withheld,
        )
        return screen, screenshot

    def _hide_private(self, tree, screenshot, screen: ScreenState):
        tree, screenshot = self._keyboard_filter.apply(
            tree, screenshot, self._keyboard, screen.width, screen.height
        )
        if not self._include_status_bar:
            tree, screenshot = self._status_bar.apply(tree, screenshot, screen.width, screen.height)
        return tree, screenshot

    def _describe_screen(self, screen: ScreenState) -> str:
        text = f"App: {screen.app or 'unknown'}. Screen: {screen.width}x{screen.height}."
        return f"{text} {KEYBOARD_OPEN}" if self._keyboard_filter.is_open else text

    def _describe_elements(self, tree: str | None) -> list[str]:
        if self._withheld:
            return [
                f"This screen is hidden, because only these apps are allowed: "
                f"{self._policy.describe()}. Press back or home, or launch an allowed app."
            ]
        return list(self._lines.values()) if tree else [NO_TREE]

    def _look_after_action(self, run, device, tree) -> str:
        """Record the screen an action led to, and describe what is new on it."""
        before, started = self._lines, time.time()
        screenshot = None
        if self._save_screenshots:
            try:
                tree, screenshot = self._capture(device, tree)
            except DeviceDisconnected:
                raise
            except DeviceError:
                pass  # some apps block screenshots; the action itself still worked
        screen, _ = self._look(run, device, started, tree, screenshot, shown=False)
        after = self._lines
        if self._withheld or tree is None:
            return "\n".join([self._describe_screen(screen), *self._describe_elements(tree)])
        if after == before:
            return SAME_ELEMENTS
        new = [line for ref, line in after.items() if before.get(ref) != line]
        if len(new) > len(after) // 2:
            return "\n".join([self._describe_screen(screen), *after.values()])
        lines = ["New or changed elements (all others keep their refs):", *new] if new else []
        if gone := [f"[{ref}]" for ref in before if ref not in after]:
            lines.append(f"Gone: {', '.join(gone)}")
        return "\n".join(lines)

    def act(self, name: str, params: dict, do: Callable[[Device], None]) -> str:
        with self._lock:
            run, device = self._current_run(), self._connect()
            return self._perform(run, device, name, params, do)

    def wait(self, seconds: float) -> str:
        with self._lock:
            run, device = self._current_run(), self._connect()
            started = time.time()
            time.sleep(seconds)
            run.action(started=started, name="wait", params={"seconds": seconds})
            try:
                now = self._look_after_action(run, device, device.ui_tree())
                now = "Nothing changed." if now == SAME_ELEMENTS else now
                return f"Waited {seconds:g} s. {now}"
            except DeviceError as e:
                self._fail(e)

    def act_at(self, name: str, element: int | None, x: int | None, y: int | None) -> str:
        """Tap or long-press an element or a point."""
        with self._lock:
            run, device = self._current_run(), self._connect()
            params: dict = {"element": element, "x": x, "y": y}
            target = None
            try:
                if element is not None:
                    if x is not None or y is not None:
                        raise DeviceError("Give either element or x and y, not both.")
                    if self._elements is None:
                        raise DeviceError("Element refs have expired. Call observe first.")
                    if element not in self._elements:
                        raise DeviceError(
                            f"Element [{element}] is not on the screen now. It may have changed or "
                            "gone since you chose it. Check the latest elements."
                        )
                    target = self._elements[element]
                    x, y = target.center
                    params = {"element": target.to_dict(), "x": x, "y": y}
                elif x is None or y is None:
                    raise DeviceError("Give an element ref, or both x and y.")
            except DeviceError as e:
                run.action(started=time.time(), name=name, params=params, error=str(e))
                raise ToolError(str(e)) from e
            point = (x, y)
            return self._perform(
                run, device, name, params, lambda d: getattr(d, name)(*point), target, point
            )

    def _perform(
        self,
        run,
        device,
        name,
        params,
        do,
        target: Element | None = None,
        point: tuple[int, int] | None = None,
    ) -> str:
        started = time.time()
        try:
            tree, in_place = device.ui_tree(), True
            if target is not None:
                tree, in_place = self._wait_for_target(device, tree, target)
            blocked = self._blocked_app(device, name, params, tree, point)
        except DeviceError as e:
            run.action(started=started, name=name, params=params, error=str(e))
            self._fail(e)
        if blocked:
            error = f"{blocked} is not an allowed app. Only these are: {self._policy.describe()}."
            run.action(started=started, name=name, params=params, error=error, blocked=True)
            raise ToolError(
                f"{name} was not done: {error} Press back or home, or launch an allowed app."
            )
        self._elements = None  # if the action fails, the screen may still have changed
        if target is not None and not in_place:
            self._refuse(run, device, name, params, tree, target)
        try:
            before = fingerprint(tree)
            moved_on = self._seen is not None and before != self._seen
            if moved_on and self._screen is not None:
                self._record_screen_before(run, tree, self._screen)
            started = time.time()
            do(device)
        except DeviceError as e:
            run.action(started=started, name=name, params=params, error=str(e))
            self._fail(e)
        run.action(started=started, name=name, params=params)
        try:
            settled, tree = wait_until_settled(device.ui_tree, before, self._settle)
            run.settled(vars(settled))
            now = self._look_after_action(run, device, tree)
        except DeviceError as e:
            self._fail(e)
        # Saying "the screen changed" would mislead if it only returned to what the agent last saw.
        reaction = "" if settled.changed and now == SAME_ELEMENTS else f"{settled.describe()} "
        note = "The screen had changed since your last look. " if moved_on else ""
        return f"{name} succeeded. {note}{reaction}{now}"

    def _blocked_app(self, device, name, params, tree, point) -> str | None:
        """Return the app that rules this action out, if any."""
        if not self._policy.allowed:
            return None
        if name == "launch_app":
            return None if self._policy.allows(params["package"]) else params["package"]
        if name == "press_key" and params["key"] in ("back", "home"):
            return None  # always allowed, to leave an app that is not
        front = device.screen_state().app
        if not self._policy.allows(front):
            return front or "An unknown app"
        return self._policy.blocked_window(tree, self._keyboard, point)

    def _wait_for_target(self, device, tree, target: Element) -> tuple[str | None, bool]:
        """Check that the target is where the agent saw it, allowing for a brief flicker."""
        deadline = time.monotonic() + self._settle.reaction
        seen = (self._elements or {}).values()
        while True:
            now = self._parse(tree)
            if any(target.is_same_target(e) for e in now) and is_same_screen(seen, now):
                return tree, True
            if time.monotonic() >= deadline:
                return tree, False
            time.sleep(self._settle.interval)
            tree = device.ui_tree()

    def _refuse(self, run, device, name, params, tree, target: Element) -> NoReturn:
        error = f"{target.describe()} has changed, moved, or gone since your last look."
        run.action(started=time.time(), name=name, params=params, error=error)
        try:
            now = self._look_after_action(run, device, tree)
        except DeviceError as e:
            self._fail(e)
        raise ToolError(f"{name} was not done: {error} {now}")

    def _record_screen_before(self, run, tree, screen: ScreenState) -> None:
        if self._policy.blocked_window(tree, self._keyboard):
            tree = None
        else:
            tree, _ = self._hide_private(tree, None, screen)
        run.screen_before_action(screen=vars(screen), tree=tree)

    def _connect(self) -> Device:
        if self._device is None:
            try:
                device = self._open_device()
                self._keyboard = device.keyboard()
                self._device = device
            except DeviceError as e:
                raise ToolError(str(e)) from e
        return self._device

    def _current_run(self) -> Recorder:
        if self._run:
            return self._run
        if cut_short := self._interrupted:  # carry on with the same task
            run = self._start(
                cut_short.task, cut_short.metadata, cut_short.implicit, continues=cut_short.run_id
            )
            self._interrupted = None
            return run
        return self._start("", {}, implicit=True)

    def _start(
        self, task: str, metadata: dict, implicit: bool, continues: str | None = None
    ) -> Recorder:
        self._run = Recorder(
            self._runs_dir,
            task=task,
            device=vars(self._connect().info()),
            implicit=implicit,
            metadata=metadata,
            save_screenshots=self._save_screenshots,
            status_bar_hidden=not self._include_status_bar,
            allowed_apps=self._policy.allowed,
            continues=continues,
        )
        self._run_is_implicit = implicit
        self._seen = None
        self._lines = {}  # a new run starts from a full list of elements
        return self._run

    def _end(self, status: str, **fields) -> None:
        if self._run is not None:
            self._run.end(status, **fields)
            self._run = None

    def _fail(self, error: DeviceError) -> NoReturn:
        if isinstance(error, DeviceDisconnected):
            self._interrupted = self._run or self._interrupted
            self._end("errored", reason=str(error))
            self._device = None
        raise ToolError(str(error)) from error


def build_server(session: Session) -> MCPServer:
    server = MCPServer(
        "droidtape", version=__version__, instructions=INSTRUCTIONS, log_level="WARNING"
    )
    queue = anyio.Lock()  # first come, first served, unlike threading.Lock

    def tool(**options):
        """Register a tool that runs in a thread, in the order requests arrive."""

        def register(function):
            @functools.wraps(function)
            async def run(*args, **kwargs):
                async with queue:
                    return await anyio.to_thread.run_sync(
                        functools.partial(function, *args, **kwargs)
                    )

            return server.tool(**options)(run)

        return register

    @tool()
    def start_run(
        task: str,
        agent: str | None = None,
        model: str | None = None,
        tags: list[str] | None = None,
    ) -> str:
        """Start recording a run of the given task. Ends any run in progress."""
        run_id = session.start_run(task, {"agent": agent, "model": model, "tags": tags or []})
        return f"Started run {run_id}"

    @tool()
    def end_run(
        outcome: Literal["success", "failure", "abandoned"], summary: str | None = None
    ) -> str:
        """Finish the current run and report whether the task was accomplished."""
        return f"Saved run {session.end_run(outcome, summary)}"

    @tool(structured_output=False)
    def observe(include_screenshot: bool = True) -> list:
        """See the screen: the app in front, its elements with refs, and a screenshot."""
        return session.observe(include_screenshot)

    @tool()
    def tap(element: int | None = None, x: int | None = None, y: int | None = None) -> str:
        """Tap an element by ref (preferred) or a point in screen pixels."""
        return session.act_at("tap", element, x, y)

    @tool()
    def long_press(element: int | None = None, x: int | None = None, y: int | None = None) -> str:
        """Long-press an element by ref (preferred) or a point in screen pixels."""
        return session.act_at("long_press", element, x, y)

    @tool()
    def swipe(x1: int, y1: int, x2: int, y2: int, duration: float = 0.3) -> str:
        """Drag from one point to another. To scroll down, swipe upward."""
        if not 0 < duration <= 10:
            raise ToolError("duration must be more than 0 and at most 10 seconds.")
        params = {"x1": x1, "y1": y1, "x2": x2, "y2": y2, "duration": duration}
        return session.act("swipe", params, lambda d: d.swipe(x1, y1, x2, y2, duration))

    @tool()
    def type_text(text: str) -> str:
        """Type into the focused text field. The text is saved in the recording."""
        return session.act("type_text", {"text": text}, lambda d: d.type_text(text))

    @tool()
    def press_key(key: Literal["back", "home", "enter"]) -> str:
        """Press a device key."""
        return session.act("press_key", {"key": key}, lambda d: d.press_key(key))

    @tool()
    def launch_app(package: str) -> str:
        """Open an app by package name, for example com.android.settings."""
        return session.act("launch_app", {"package": package}, lambda d: d.launch_app(package))

    @tool()
    def wait(seconds: float) -> str:
        """Pause for a fixed time, up to 30 seconds, then return the elements on screen."""
        if not 0 <= seconds <= MAX_WAIT:
            raise ToolError(f"seconds must be between 0 and {MAX_WAIT:.0f}.")
        return session.wait(seconds)

    return server

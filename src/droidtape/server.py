"""The MCP server agents connect to. Everything that crosses it is recorded."""

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import __version__
from .device import Device, DeviceDisconnected, DeviceError, Element, parse_elements
from .recording import Recorder
from .settle import SettlePolicy, fingerprint, wait_until_settled

INSTRUCTIONS = """\
Controls one Android device and records everything you do on it.
Call start_run with the task first, then repeat: observe, act. Call end_run when finished.
Element refs like [7] come from the latest observe and expire after any action.
After each action, droidtape waits briefly for the screen to settle and says whether it changed.
Slow content may still be loading, so wait and observe again if something is missing.
"""
MAX_WAIT = 30.0


class Session:
    """One agent connection: a device, opened on first use, and the current run."""

    def __init__(
        self,
        open_device: Callable[[], Device],
        runs_dir: Path,
        save_screenshots: bool,
        settle: SettlePolicy | None = None,
    ):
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
            return self._start(task, metadata, implicit=False).run_id

    def end_run(self, outcome: str, summary: str | None) -> str:
        with self._lock:
            if self._run is None:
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
                screen = device.screen_state()
                tree = device.ui_tree()
                screenshot = device.screenshot() if include_screenshot else None
            except DeviceError as e:
                self._fail(e)
            elements = parse_elements(tree)
            self._elements = {e.ref: e for e in elements}
            run.observation(
                started=started, screen=vars(screen), screenshot=screenshot, tree=tree
            )
            lines = [f"App: {screen.app or 'unknown'}. Screen: {screen.width}x{screen.height}."]
            if tree is None:
                lines.append("UI tree unavailable: use the screenshot and coordinates.")
            lines += [e.describe() for e in elements]
            content: list = ["\n".join(lines)]
            if screenshot:
                content.append(Image(data=screenshot, format="jpeg"))
            return content

    def act(self, name: str, params: dict, do: Callable[[Device], None]) -> str:
        with self._lock:
            run, device = self._current_run(), self._connect()
            return self._perform(run, device, name, params, do)

    def wait(self, seconds: float) -> str:
        with self._lock:
            run = self._current_run()
            self._elements = None
            started = time.time()
            time.sleep(seconds)
            run.action(started=started, name="wait", params={"seconds": seconds})
            return f"Waited {seconds:g} s."

    def act_at(self, name: str, element: int | None, x: int | None, y: int | None) -> str:
        """Tap or long-press an element or a point."""
        with self._lock:
            run, device = self._current_run(), self._connect()
            params: dict = {"element": element, "x": x, "y": y}
            try:
                if element is not None:
                    if x is not None or y is not None:
                        raise DeviceError("Give either element or x and y, not both.")
                    if self._elements is None:
                        raise DeviceError("Element refs have expired. Call observe first.")
                    if element not in self._elements:
                        raise DeviceError(f"There is no element [{element}] on this screen.")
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
                run, device, name, params, lambda d: getattr(d, name)(*point)
            )

    def _perform(self, run, device, name, params, do) -> str:
        self._elements = None  # even a failed action may have changed the screen
        started = time.time()
        try:
            before = fingerprint(device.ui_tree())
            started = time.time()
            do(device)
        except DeviceError as e:
            run.action(started=started, name=name, params=params, error=str(e))
            self._fail(e)
        run.action(started=started, name=name, params=params)
        try:
            settled = wait_until_settled(device.ui_tree, before, self._settle)
        except DeviceError as e:
            self._fail(e)
        run.settled(vars(settled))
        return f"{name} succeeded. {settled.describe()}"

    def _connect(self) -> Device:
        if self._device is None:
            try:
                self._device = self._open_device()
            except DeviceError as e:
                raise ToolError(str(e)) from e
        return self._device

    def _current_run(self) -> Recorder:
        return self._run or self._start("", {}, implicit=True)

    def _start(self, task: str, metadata: dict, implicit: bool) -> Recorder:
        self._run = Recorder(
            self._runs_dir,
            task=task,
            device=vars(self._connect().info()),
            implicit=implicit,
            metadata=metadata,
            save_screenshots=self._save_screenshots,
        )
        self._run_is_implicit = implicit
        return self._run

    def _end(self, status: str, **fields) -> None:
        if self._run is not None:
            self._run.end(status, **fields)
            self._run = None

    def _fail(self, error: DeviceError):
        if isinstance(error, DeviceDisconnected):
            self._end("errored", reason=str(error))
            self._device = None
        raise ToolError(str(error)) from error


def build_server(session: Session) -> MCPServer:
    server = MCPServer(
        "droidtape", version=__version__, instructions=INSTRUCTIONS, log_level="WARNING"
    )

    @server.tool()
    def start_run(
        task: str, agent: str | None = None, model: str | None = None,
        tags: list[str] | None = None,
    ) -> str:
        """Start recording a run of the given task. Ends any run in progress."""
        run_id = session.start_run(task, {"agent": agent, "model": model, "tags": tags or []})
        return f"Started run {run_id}"

    @server.tool()
    def end_run(
        outcome: Literal["success", "failure", "abandoned"], summary: str | None = None
    ) -> str:
        """Finish the current run and report whether the task was accomplished."""
        return f"Saved run {session.end_run(outcome, summary)}"

    @server.tool(structured_output=False)
    def observe(include_screenshot: bool = True) -> list:
        """See the screen: the app in front, its elements with refs, and a screenshot."""
        return session.observe(include_screenshot)

    @server.tool()
    def tap(element: int | None = None, x: int | None = None, y: int | None = None) -> str:
        """Tap an element by ref (preferred) or a point in screen pixels."""
        return session.act_at("tap", element, x, y)

    @server.tool()
    def long_press(element: int | None = None, x: int | None = None, y: int | None = None) -> str:
        """Long-press an element by ref (preferred) or a point in screen pixels."""
        return session.act_at("long_press", element, x, y)

    @server.tool()
    def swipe(x1: int, y1: int, x2: int, y2: int, duration: float = 0.3) -> str:
        """Drag from one point to another. To scroll down, swipe upward."""
        if not 0 < duration <= 10:
            raise ToolError("duration must be more than 0 and at most 10 seconds.")
        params = {"x1": x1, "y1": y1, "x2": x2, "y2": y2, "duration": duration}
        return session.act("swipe", params, lambda d: d.swipe(**params))

    @server.tool()
    def type_text(text: str) -> str:
        """Type into the focused text field. The text is saved in the recording."""
        return session.act("type_text", {"text": text}, lambda d: d.type_text(text))

    @server.tool()
    def press_key(key: Literal["back", "home", "enter"]) -> str:
        """Press a device key."""
        return session.act("press_key", {"key": key}, lambda d: d.press_key(key))

    @server.tool()
    def launch_app(package: str) -> str:
        """Open an app by package name, for example com.android.settings."""
        return session.act("launch_app", {"package": package}, lambda d: d.launch_app(package))

    @server.tool()
    def wait(seconds: float) -> str:
        """Pause for a fixed time, up to 30 seconds. Does not check whether the screen changed."""
        if not 0 <= seconds <= MAX_WAIT:
            raise ToolError(f"seconds must be between 0 and {MAX_WAIT:.0f}.")
        return session.wait(seconds)

    return server

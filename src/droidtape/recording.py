"""Durable run recordings.

A run is a directory holding an append-only `events.jsonl`, plus `screens/` and `trees/`
files that events refer to. Files are synced before the event that names them, so every
event that can be read is complete. The format is unstable until ADR-0003 is accepted.
"""

import json
import os
import secrets
import time
from datetime import UTC, datetime
from pathlib import Path

from . import __version__

FORMAT_VERSION = "0"


class Recorder:
    """Writes one run."""

    def __init__(
        self,
        runs_dir: Path,
        *,
        task: str,
        device: dict,
        implicit: bool = False,
        metadata: dict | None = None,
        save_screenshots: bool = True,
        status_bar_hidden: bool = True,
        allowed_apps: list[str] | None = None,
        continues: str | None = None,
    ):
        self.run_id = f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{secrets.token_hex(3)}"
        self.path = Path(runs_dir) / self.run_id
        self.save_screenshots = save_screenshots
        self.task, self.metadata, self.implicit = task, metadata or {}, implicit
        self.ended = False
        self._files = 0
        runs_dir.mkdir(parents=True, exist_ok=True)
        ignore = runs_dir / ".gitignore"
        if not ignore.exists():
            ignore.write_text("# Recordings can contain personal data.\n*\n")
        self.path.mkdir(mode=0o700)
        for name in ("screens", "trees"):
            (self.path / name).mkdir()
        self._log = open(self.path / "events.jsonl", "ab")  # noqa: SIM115 - open until end()
        self._write(
            "run_started",
            run_id=self.run_id,
            format_version=FORMAT_VERSION,
            tool_version=__version__,
            task=task,
            implicit=implicit,
            metadata=metadata or {},
            device=device,
            screenshots_saved=save_screenshots,
            status_bar_hidden=status_bar_hidden,
            allowed_apps=allowed_apps or [],
            continues=continues,
        )

    def observation(
        self,
        *,
        started: float,
        screen: dict,
        screenshot: bytes | None,
        tree: str | None,
        screenshot_shown: bool,
        withheld: bool = False,
    ) -> None:
        """Record what was on screen, and whether the agent was given the screenshot.

        `withheld` means the app is not allowed, so its content was neither shown nor saved.
        """
        self._files += 1
        saved = screenshot if self.save_screenshots else None
        self._write(
            "observation",
            duration=time.time() - started,
            screen=screen,
            screenshot=self._save(f"screens/{self._files:05d}.jpg", saved),
            tree=self._save(
                f"trees/{self._files:05d}.xml", None if tree is None else tree.encode()
            ),
            degraded=tree is None and not withheld,
            withheld=withheld,
            screenshot_shown=screenshot_shown,
        )

    def screen_before_action(self, *, screen: dict, tree: str | None) -> None:
        """Record that the screen had changed since the agent last looked at it."""
        self._files += 1
        self._write(
            "screen_before_action",
            screen=screen,
            tree=self._save(
                f"trees/{self._files:05d}.xml", None if tree is None else tree.encode()
            ),
        )

    def action(
        self,
        *,
        started: float,
        name: str,
        params: dict,
        error: str | None = None,
        blocked: bool = False,
    ) -> None:
        self._write(
            "action",
            duration=time.time() - started,
            name=name,
            params=params,
            ok=error is None,
            error=error,
            blocked=blocked,
        )

    def settled(self, result: dict) -> None:
        """Record how the screen reacted to the action just recorded."""
        self._write("settled", **result)

    def end(self, status: str, *, outcome: str | None = None, reason: str | None = None) -> None:
        if not self.ended:
            self._write("run_ended", status=status, outcome=outcome, reason=reason)
            self._log.close()
            self.ended = True

    def _save(self, name: str, data: bytes | None) -> str | None:
        if data is None:
            return None
        with open(self.path / name, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        return name

    def _write(self, kind: str, **fields) -> None:
        event = {"type": kind, "time": time.time(), **fields}
        self._log.write(json.dumps(event, ensure_ascii=False).encode() + b"\n")
        self._log.flush()
        os.fsync(self._log.fileno())


def load_run(path: Path) -> dict:
    """Read a run: its start fields, status, and steps (FR-REC-010)."""
    events = []
    with open(Path(path) / "events.jsonl", "rb") as f:
        for line in f:
            if not line.endswith(b"\n"):
                break  # cut short by a crash
            events.append(json.loads(line))
    if not events or events[0]["type"] != "run_started":
        raise ValueError(f"{path} is not a readable droidtape run")
    start, last = events[0], events[-1]
    ended = last["type"] == "run_ended"
    steps, observations, just_before = [], [], None
    for event in events[1:]:
        if event["type"] == "observation":
            observations.append(event)
        elif event["type"] == "screen_before_action":
            just_before = event
        elif event["type"] == "action":
            steps.append(
                {
                    "observations": observations,
                    "just_before": just_before,
                    "action": event,
                    "settled": None,
                }
            )
            observations, just_before = [], None
        elif event["type"] == "settled":
            steps[-1]["settled"] = {k: event[k] for k in ("changed", "stable", "duration")}
    if observations:
        steps.append(
            {"observations": observations, "just_before": None, "action": None, "settled": None}
        )
    return {
        **{k: v for k, v in start.items() if k not in ("type", "time")},
        "status": last["status"] if ended else "incomplete",
        "outcome": last["outcome"] if ended else None,
        "reason": last["reason"] if ended else None,
        "started": start["time"],
        "duration": last["time"] - start["time"],
        "steps": steps,
    }


def list_runs(runs_dir: Path) -> list[Path]:
    """Return run directories, newest first."""
    return sorted((p.parent for p in Path(runs_dir).glob("*/events.jsonl")), reverse=True)


def summarize(path: Path) -> dict:
    """Return the fields of a run worth listing, even if the run cannot be read."""
    summary = {
        "run_id": path.name,
        "status": "unreadable",
        "outcome": None,
        "task": "",
        "started": None,
        "duration": None,
        "steps": 0,
        "device": "",
    }
    try:
        run = load_run(path)
        device = f"{run['device']['model']}, Android {run['device']['android_version']}"
    except (OSError, ValueError, KeyError):
        return summary
    return summary | {k: run[k] for k in summary} | {"steps": len(run["steps"]), "device": device}

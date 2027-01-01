"""Compare two groups of runs of one task: did a change make the agent better or worse?

The answer is often "can't tell", because agents vary from run to run. Runs that say nothing
about the agent, such as those cut short by a disconnect, are left out but always listed.
"""

import functools
import re
from collections import Counter
from dataclasses import dataclass, field
from math import comb, hypot, sqrt
from pathlib import Path
from statistics import median

from .device import parse_elements
from .recording import list_runs, load_run

SIGNIFICANT = 0.05  # how unlikely a gap must be by chance before we call it real
ENOUGH = 4  # successful runs needed in each group before their steps and time are compared
NEARBY = 0.05  # taps this close, as a share of the screen width, count as the same place
REPEAT = 5  # actions in a row that must recur before they count as repeated work
STUCK = 3  # times the same action on the same screen before it counts as being stuck
SHOWN = 12  # most struggles listed in the text report; --json has them all
STRUGGLES = {
    "failed": "Failed",
    "cleared": "Cleared",
    "repeated": "Repeated",
    "stuck": "Stuck",
    "changed": "Changed",
}
# Clear and delete keys, by resource ID (the same in every language) or by label.
ERASER_ID = re.compile(r"(?:^|_)(?:clear|del|delete|backspace|erase)(?:_|$)", re.IGNORECASE)
ERASER_LABEL = re.compile(r"C|AC|CE|⌫|clear|delete|backspace", re.IGNORECASE)
# Clocks and countdowns, such as 0:28 or "28 s", which tick while nothing else happens.
TICKING = re.compile(r"\d+(?::\d\d)+|\d+(?=\s?s(?:ec(?:ond)?s?)?\b)", re.IGNORECASE)
DAMAGED = (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError)
CALL_SCREENS = ("incallui", "com.google.android.dialer")
_parse = functools.lru_cache(maxsize=256)(parse_elements)  # each check looks at the same screens


@dataclass
class Action:
    step: int  # as numbered by `droidtape show`
    name: str
    params: dict
    blocked: bool
    target: tuple | None = None  # what identifies the element acted on, wherever it is
    label: str = ""
    point: tuple[int, int] | None = None
    width: int = 0
    tree: str | None = None  # the screen it was done on, if that was recorded

    def is_same(self, other: "Action") -> bool:
        """Whether two actions are equivalent (FR-RPL-011)."""
        if (self.name, self.blocked) != (other.name, other.blocked):
            return False
        if self.point and other.point:
            if self.target and other.target:
                return self.target == other.target
            gap = hypot(self.point[0] - other.point[0], self.point[1] - other.point[1])
            return gap <= NEARBY * max(self.width, other.width)
        if self.name == "swipe":
            (way, length), (other_way, other_length) = _swipe(self.params), _swipe(other.params)
            return way == other_way and 2 * min(length, other_length) >= max(length, other_length)
        return self.params == other.params

    def describe(self) -> str:
        if self.point:
            what = repr(self.label) if self.label else "({}, {})".format(*self.point)
        elif self.name == "swipe":
            what = _swipe(self.params)[0]
        else:
            what = " ".join(
                repr(v) if self.name == "type_text" else str(v) for v in self.params.values()
            )
        return f"{self.name} {what}" + (" (not allowed)" if self.blocked else "")


@dataclass
class Attempt:
    """One run, and what it says about the agent."""

    run_id: str
    task: str = ""
    success: bool = False
    left_out: str | None = None  # why this run does not count
    notes: list[str] = field(default_factory=list)
    steps: int = 0
    duration: float = 0
    actions: list[Action] = field(default_factory=list)
    struggles: list[dict] = field(default_factory=list)
    device: str = ""
    apps: str = ""
    model: str = ""


def compare(
    before: Path,
    after: Path,
    *,
    expect_text: str | None = None,
    exclude: list[str] | None = None,
    any_task: bool = False,
) -> dict:
    """Compare the runs in two folders. Raises ValueError if they cannot be compared."""
    if before.resolve() == after.resolve():
        raise ValueError("Give two different folders, one for each version of the agent.")
    if expect_text is not None and not expect_text.strip():
        raise ValueError("--expect-text needs some text to look for.")
    groups: dict[str, list[Attempt]] = {}
    unknown = set(exclude or ())
    for name, folder in (("before", before), ("after", after)):
        paths = list_runs(folder)
        if not paths:
            raise ValueError(f"There are no runs in {folder}.")
        groups[name] = [_attempt(p, expect_text, exclude or ()) for p in reversed(paths)]
        unknown -= {p.name for p in paths}
    if unknown:
        raise ValueError(f"No such run to exclude: {', '.join(sorted(unknown))}")
    used = {name: [a for a in group if not a.left_out] for name, group in groups.items()}
    everyone = used["before"] + used["after"]
    tasks: dict[str, str] = {}
    for attempt in everyone:
        tasks.setdefault(_plain(attempt.task), attempt.task)
    if len(tasks) > 1 and not any_task:
        listed = "".join(f"\n  {task or '(no task)'}" for task in tasks.values())
        raise ValueError(
            f"These runs are not all of the same task:{listed}\nPut each task in its own folder, "
            "or use --any-task if these are the same task in different words."
        )
    good = [a for a in used["before"] if a.success]
    bad = [a for a in used["after"] if not a.success]
    sides = {
        name: _summary(folder, groups[name], used[name])
        for name, folder in (("before", before), ("after", after))
    }
    return {
        "tasks": list(tasks.values()),
        "success_from": "screen" if expect_text else "agent",
        "expect_text": expect_text,
        **sides,
        "verdict": _verdict(sides["before"], sides["after"]),
        "effort": _effort(used["before"], used["after"]),
        "warnings": _warnings(used),
        "differences": [_first_difference(a, good) for a in bad] if good else [],
    }


def chance(wins_a: int, runs_a: int, wins_b: int, runs_b: int) -> float:
    """How often a gap at least this unlikely arises by luck (Fisher's exact test, two-sided)."""
    wins, runs = wins_a + wins_b, runs_a + runs_b

    def ways(a: int) -> int:
        return comb(runs_a, a) * comb(runs_b, wins - a)

    seen = ways(wins_a)
    possible = range(max(0, wins - runs_b), min(runs_a, wins) + 1)
    return sum(w for w in map(ways, possible) if w <= seen) / comb(runs, wins)


def rank_chance(a: list[float], b: list[float]) -> float:
    """How often groups at least this far apart arise by luck (exact rank-sum test, two-sided).

    It asks whether one group is usually higher, so one odd run does not decide the answer.
    """
    if len(a) > len(b):
        a, b = b, a
    everyone = a + b
    # Twice the usual rank, so that tied values share a whole number.
    ranks = [2 * sum(o < v for o in everyone) + everyone.count(v) + 1 for v in everyone]
    # ways[k] counts the choices of k runs by their rank sum. Each count has its own fixed-width
    # slot inside one large integer, which stays fast for hundreds of runs.
    size = len(everyone) // 8 + 1
    ways = [1] + [0] * len(a)
    for rank in ranks:
        for k in range(len(a), 0, -1):
            ways[k] += ways[k - 1] << (8 * size * rank)
    middle = len(a) * (len(everyone) + 1)
    seen = abs(sum(ranks[: len(a)]) - middle)
    counts = ways[-1].to_bytes(size * (2 * middle + 1), "little")
    extreme = sum(
        int.from_bytes(counts[size * total : size * (total + 1)], "little")
        for total in range(2 * middle + 1)
        if abs(total - middle) >= seen
    )
    return extreme / comb(len(everyone), len(a))


def plausible_gap(wins_a: int, runs_a: int, wins_b: int, runs_b: int) -> tuple[float, float]:
    """The range the true change in success rate probably lies in (Newcombe's 95% interval)."""

    def rate(wins, runs):
        z = 1.96
        middle = (wins + z * z / 2) / (runs + z * z)
        reach = z * sqrt(wins * (runs - wins) / runs + z * z / 4) / (runs + z * z)
        return wins / runs, middle - reach, middle + reach

    (a, low_a, high_a), (b, low_b, high_b) = rate(wins_a, runs_a), rate(wins_b, runs_b)
    return b - a - hypot(b - low_b, high_a - a), b - a + hypot(high_b - b, a - low_a)


def _attempt(path: Path, expect_text: str | None, exclude) -> Attempt:
    attempt = Attempt(path.name)
    try:
        run = load_run(path)
        attempt.task, attempt.steps, attempt.duration = (
            run["task"],
            len(run["steps"]),
            run["duration"],
        )
        attempt.device = f"{run['device']['model']}, Android {run['device']['android_version']}"
        attempt.apps = ", ".join(sorted(run.get("allowed_apps") or [])) or "any app"
        attempt.model = run["metadata"].get("model") or ""
        attempt.actions = _actions(path, run)
        attempt.struggles = _struggles(path, run, attempt.actions)
    except DAMAGED:
        attempt.left_out = "the recording cannot be read"
        return attempt
    if path.name in exclude:
        attempt.left_out = "excluded by you"
    elif run["status"] == "errored":
        attempt.left_out = f"cut short: {run['reason']}"
    elif run.get("continues"):
        attempt.left_out = f"picks up part-way, after {run['continues']} was cut short"
    elif run["status"] == "incomplete":
        attempt.left_out = "still recording, or droidtape was stopped suddenly"
    else:
        _judge(attempt, path, run, expect_text)
    if not attempt.left_out and not attempt.success and _saw_call(run):
        attempt.notes.append(
            "failed, and a phone call screen appeared; exclude it if the call got in the way"
        )
    if expect_text is None and run["status"] == "aborted" and not attempt.left_out:
        attempt.notes.append(
            "counted as failed because the agent never called end_run; "
            "--expect-text would check the screen instead"
        )
    return attempt


def _judge(attempt: Attempt, path: Path, run: dict, expect_text: str | None) -> None:
    """Decide whether the run succeeded, or that it cannot be known."""
    claim, quit_early = run["outcome"], run["status"] == "aborted"
    if expect_text is None:
        attempt.success = claim == "success"
        if claim is None and not quit_early:
            attempt.left_out = "the agent did not report an outcome; try --expect-text"
        return
    looks = [seen for step in run["steps"] for seen in step["observations"]]
    if looks and looks[-1]["degraded"]:
        attempt.left_out = "the last screen could not be read, so the text cannot be checked"
        return
    left = _before_going_home(run["steps"])
    found = any(_shows(_tree(path, look), expect_text) for look in (*looks[-1:], left))
    attempt.success = found
    if found and looks and _shows(_tree(path, looks[0]), expect_text):
        attempt.notes.append(
            "the text was already on the first screen, so finding it at the end "
            "does not show that the agent did the task"
        )
    if found and quit_early:
        attempt.notes.append(
            "counted as a success because the text was on the last screen, "
            "but the agent never called end_run"
        )
    elif claim == "success" and not found:
        attempt.notes.append("the agent said it succeeded, but the text was not on the last screen")
    elif claim in ("failure", "abandoned") and found:
        attempt.notes.append(f"the agent reported {claim}, but the text was on the last screen")


def _before_going_home(steps: list[dict]) -> dict | None:
    """Return the last screen before the agent went home, if that is the last thing it did."""
    for number in range(len(steps) - 1, -1, -1):
        action = steps[number]["action"]
        if not action or action["name"] == "wait":
            continue
        if action["name"] != "press_key" or action["params"]["key"] != "home" or not action["ok"]:
            return None
        looks = [look for step in steps[: number + 1] for look in step["observations"]]
        return steps[number]["just_before"] or (looks[-1] if looks else None)
    return None


def _tree(path: Path, look: dict | None) -> str | None:
    if not look or not look["tree"]:
        return None
    return (path / look["tree"]).read_text(encoding="utf-8")


def _shows(tree: str | None, text: str) -> bool:
    """Whether an element shows the text as whole words, so 1,081 is not found in 11,081."""
    words = r"\s+".join(map(re.escape, text.split()))
    whole = re.compile(rf"(?<!\w)(?<!\d[.,]){words}(?!\w)(?![.,]\d)", re.IGNORECASE)
    return any(whole.search(e.text) or whole.search(e.description) for e in _parse(tree))


def _saw_call(run: dict) -> bool:
    return any(
        name in (seen["screen"]["app"] or "")
        for step in run["steps"]
        for seen in step["observations"]
        for name in CALL_SCREENS
    )


def _actions(path: Path, run: dict) -> list[Action]:
    """Return what the agent did, without waits and actions that did not happen."""
    actions, seen = [], None
    for number, step in enumerate(run["steps"], 1):
        seen = step["observations"][-1] if step["observations"] else seen
        event = step["action"]
        if not event or event["name"] == "wait" or not (event["ok"] or event.get("blocked")):
            continue
        params = event["params"]
        action = Action(number, event["name"], params, bool(event.get("blocked")))
        on = step["just_before"] or (step["observations"][-1] if step["observations"] else None)
        action.tree = on["tree"] if on else None
        if "element" in params and params.get("x") is not None:
            action.point = (params["x"], params["y"])
            action.width = seen["screen"]["width"] if seen else 0
            element = params["element"]
            if element is None:
                element = _element_at(_tree(path, step["just_before"] or seen), action.point)
            if element:
                name = element["text"] or element["description"] or element.get("label", "")
                action.label = name or element["resource_id"].rsplit("/", 1)[-1]
                if element["type"] == "EditText" and element["resource_id"]:
                    name = ""  # what a field contains does not change which field it is
                if name or element["resource_id"]:
                    action.target = (element["type"], element["resource_id"], name)
        actions.append(action)
    return actions


def struggles(path: Path, run: dict) -> list[dict]:
    """Return signs of trouble in a loaded run, or none if its screens cannot be read."""
    try:
        return _struggles(path, run, _actions(path, run))
    except DAMAGED:
        return []


def _struggles(path: Path, run: dict, actions: list[Action]) -> list[dict]:
    """Return signs of trouble in a run, whether or not it succeeded in the end."""
    found = []
    for number, step in enumerate(run["steps"], 1):
        event = step["action"]
        if event and not event["ok"] and not event.get("blocked"):
            found.append(
                {
                    "kind": "failed",
                    "step": number,
                    "what": f"{event['name']} failed: {event['error']}",
                }
            )
    repeated = _repeated(actions)
    found += _cleared(path, run) + repeated + _changed(path, run)
    found += _stuck(path, actions, {step for r in repeated for step in r.pop("steps")})
    return sorted(found, key=lambda s: s["step"])


def _cleared(path: Path, run: dict) -> list[dict]:
    """Find where the agent erased something it had entered itself.

    Clearing what an app had already filled in is routine, so that does not count.
    """
    found, entered = [], False
    name, text = None, ""
    for number, step in enumerate(run["steps"], 1):
        looks = step["observations"]
        before = _active_field(_tree(path, looks[-1])) if looks else None
        if before is None or before[0] != name:
            entered = False  # another field, or another screen
        name, text = before or (None, "")
        following = run["steps"][number]["observations"] if number < len(run["steps"]) else []
        after = _active_field(_tree(path, following[0])) if following else None
        event = step["action"]
        if not (before and after and event and event["ok"] and after[0] == name):
            continue
        old, new = _bare(text), _bare(after[1])
        if old == new:
            continue
        if len(new) > len(old) and old in new:
            entered = True
        elif old not in new:
            if entered and _is_eraser(event["params"].get("element")):
                found.append({"kind": "cleared", "step": number, "what": f"cleared {text!r}"})
            entered = False
    return found


def _active_field(tree: str | None) -> tuple[tuple, str] | None:
    fields = [e for e in _parse(tree) if e.type == "EditText" and "focused" in e.states]
    return ((fields[0].resource_id, fields[0].bounds[:2]), fields[0].text) if fields else None


def _bare(text: str) -> str:
    """Drop separators that move as a number grows."""
    return re.sub(r"[\s,.](?=\d{3}(?!\d))", "", text)


def _is_eraser(element: dict | None) -> bool:
    if not element:
        return False
    return bool(
        ERASER_ID.search(element["resource_id"].rsplit("/", 1)[-1])
        or any(ERASER_LABEL.fullmatch(element[k]) for k in ("text", "description"))
    )


def _repeated(actions: list[Action]) -> list[dict]:
    """Find stretches of actions the agent had already done earlier in the run."""
    found, at = [], 0
    while at < len(actions):
        longest = 0
        for earlier in range(at):
            length = 0
            while (
                earlier + length < at
                and at + length < len(actions)
                and actions[at + length].is_same(actions[earlier + length])
            ):
                length += 1
            longest = max(longest, length)
        stretch = actions[at : at + longest]
        # Scrolling on and on is not repeated work.
        if longest >= REPEAT and len({a.describe() for a in stretch}) > 2:
            found.append(
                {
                    "kind": "repeated",
                    "step": stretch[0].step,
                    "what": f"repeated {longest} earlier actions, from "
                    f"{stretch[0].describe()} to {stretch[-1].describe()}",
                    "steps": [a.step for a in stretch],
                }
            )
            at += longest
        else:
            at += 1
    return found


def _stuck(path: Path, actions: list[Action], known: set[int]) -> list[dict]:
    """Find where the agent kept doing the same thing on a screen that kept coming back.

    Steps already known to be repeated work are not reported twice.
    """

    @functools.cache
    def content(tree: str) -> tuple:
        return tuple(
            (
                e.type,
                e.resource_id,
                e.text if e.type == "EditText" else TICKING.sub("#", e.text),
                TICKING.sub("#", e.description),
            )
            for e in _parse(_tree(path, {"tree": tree}))
        )

    tries: dict[tuple, list] = {}
    for action in actions:
        if action.tree and content(action.tree):
            tries.setdefault((content(action.tree), action.target, action.describe()), []).append(
                action
            )
    found, end = [], 0
    for same in sorted((t for t in tries.values() if len(t) >= STUCK), key=lambda t: t[0].step):
        if same[0].step < end or known & {a.step for a in same}:
            continue  # another part of the same loop
        end = same[-1].step
        found.append(
            {
                "kind": "stuck",
                "step": same[1].step,
                "what": f"{same[0].describe()} again on the same screen, {len(same)} times in all",
            }
        )
    return found


def _changed(path: Path, run: dict) -> list[dict]:
    """Find where the text in the active field changed although the agent did nothing.

    Other text is ignored, because clocks, adverts, and loading pages change all the time.
    """
    found, settled = [], True
    for number, step in enumerate(run["steps"], 1):
        looks = [*step["observations"], *filter(None, [step["just_before"]])]
        fields = [_active_field(_tree(path, look)) for look in looks]
        # If the screen was still moving, the first change may be the last action's doing.
        for look in range(0 if settled else 1, len(looks) - 1):
            old, new = fields[look], fields[look + 1]
            if old and new and old[0] == new[0] and _bare(old[1]) != _bare(new[1]):
                found.append(
                    {
                        "kind": "changed",
                        "step": number,
                        "what": f"{old[1]!r} became {new[1]!r}, no action recorded",
                        "look": look,  # the last look with the old text
                        "seen": look + 1 < len(step["observations"]),
                    }
                )
        settled = not step["settled"] or step["settled"]["stable"]
    return found


def _element_at(tree: str | None, point: tuple[int, int]) -> dict | None:
    x, y = point
    under = [
        e for e in _parse(tree) if e.bounds[0] <= x < e.bounds[2] and e.bounds[1] <= y < e.bounds[3]
    ]
    under = [e for e in under if "clickable" in e.states] or under

    def area(e):
        return (e.bounds[2] - e.bounds[0]) * (e.bounds[3] - e.bounds[1])

    return min(under, key=area).to_dict() if under else None


def _swipe(params: dict) -> tuple[str, float]:
    across, down = params["x2"] - params["x1"], params["y2"] - params["y1"]
    if abs(across) > abs(down):
        return ("right" if across > 0 else "left"), hypot(across, down)
    return ("down" if down > 0 else "up"), hypot(across, down)


def _plain(task: str) -> str:
    return " ".join(re.findall(r"[^\W_]+|[+*/%=<>-]", task.lower()))


def _summary(folder: Path, group: list[Attempt], used: list[Attempt]) -> dict:
    wins = [a for a in used if a.success]

    def spread(values):
        return {"median": median(values), "min": min(values), "max": max(values)}

    return {
        "folder": str(folder),
        "succeeded": len(wins),
        "counted": len(used),
        "steps": spread([a.steps for a in wins]) if wins else None,
        "duration": spread([a.duration for a in wins]) if wins else None,
        "failed": [a.run_id for a in used if not a.success],
        "struggles": {
            kind: {
                "count": sum(s["kind"] == kind for a in used for s in a.struggles),
                "runs": sum(any(s["kind"] == kind for s in a.struggles) for a in used),
            }
            for kind in STRUGGLES
        },
        "struggled": [{"run_id": a.run_id, **s} for a in used for s in a.struggles],
        "left_out": [{"run_id": a.run_id, "why": a.left_out} for a in group if a.left_out],
        "notes": [{"run_id": a.run_id, "note": n} for a in used for n in a.notes],
    }


def _verdict(before: dict, after: dict) -> dict:
    (wins_a, runs_a), (wins_b, runs_b) = (
        (side["succeeded"], side["counted"]) for side in (before, after)
    )
    if not runs_a or not runs_b:
        empty = "before" if not runs_a else "after"
        return {"result": "unclear", "chance": None, "why": f"no {empty} runs could be counted."}
    luck = chance(wins_a, runs_a, wins_b, runs_b)
    gap = wins_b * runs_a - wins_a * runs_b
    if luck < SIGNIFICANT:
        return {
            "result": "better" if gap > 0 else "worse",
            "chance": luck,
            "why": f"a gap this size would be unusual by chance (p = {luck:.2g}).",
        }
    if chance(runs_a, runs_a, 0, runs_b) >= SIGNIFICANT:
        why = "there are too few runs for any result to be convincing."
    elif gap == 0:
        low, high = plausible_gap(wins_a, runs_a, wins_b, runs_b)
        return {
            "result": "no_difference_found",
            "chance": luck,
            "plausible_gap": [low, high],
            "why": "both succeeded equally often.",
        }
    else:
        why = (
            f"a gap this size could be chance (p = {luck:.2g}). To settle it, choose "
            "a larger number of runs and record that many before comparing again."
        )
    return {"result": "unclear", "chance": luck, "why": why}


def _effort(before: list[Attempt], after: list[Attempt]) -> list[dict]:
    """Say where successful runs usually took more or less, beyond what chance explains."""
    before, after = ([a for a in group if a.success] for group in (before, after))
    if min(len(before), len(after)) < ENOUGH:
        return []
    found = []
    for measure in ("steps", "duration"):
        old, new = ([getattr(a, measure) for a in group] for group in (before, after))
        luck = rank_chance(old, new)
        if luck < SIGNIFICANT:
            higher = sum((n > o) - (n < o) for n in new for o in old)
            found.append(
                {"measure": measure, "after_took": "more" if higher > 0 else "less", "chance": luck}
            )
    return found


def _warnings(used: dict[str, list[Attempt]]) -> list[str]:
    warnings = []
    for what, name in (("devices", "device"), ("allowed apps", "apps")):
        before, after = ({getattr(a, name) for a in used[side]} for side in ("before", "after"))
        if before and after and before != after:
            warnings.append(
                f"The {what} differ: {'; '.join(sorted(before))} before, "
                f"{'; '.join(sorted(after))} after."
            )
    for side, attempts in used.items():
        models = sorted({a.model for a in attempts if a.model})
        if len(models) > 1:
            warnings.append(f"The {side} runs used more than one model: {', '.join(models)}.")
    return warnings


def _first_difference(failed: Attempt, good: list[Attempt]) -> dict:
    """Find where a failed run left the path of the most similar successful one."""

    def shared(other: Attempt) -> int:
        count = 0
        for mine, theirs in zip(failed.actions, other.actions, strict=False):
            if not mine.is_same(theirs):
                break
            count += 1
        return count

    closest = max(
        good, key=lambda g: (shared(g), -abs(len(g.actions) - len(failed.actions)), g.run_id)
    )
    at = shared(closest)
    did = failed.actions[at] if at < len(failed.actions) else None
    instead = closest.actions[at] if at < len(closest.actions) else None
    return {
        "run_id": failed.run_id,
        "compared_with": closest.run_id,
        "step": did.step if did else None,
        "after_step": failed.actions[at - 1].step if at else 0,
        "did": did.describe() if did else None,
        "instead_of": instead.describe() if instead else None,
    }


def render(report: dict) -> str:
    """Describe a comparison in plain text."""
    before, after = report["before"], report["after"]
    tasks = [t or "(no task)" for t in report["tasks"]] or ["(no runs counted)"]
    more = f" (and {len(tasks) - 1} other wordings)" if len(tasks) > 1 else ""
    lines = [
        f"Task      {tasks[0]}{more}",
        f"Before    {before['folder']}",
        f"After     {after['folder']}",
        "",
    ]

    def row(name, value):
        lines.append(f"{name:10}{value(before):22}{value(after)}".rstrip())

    def spread(key, unit=""):
        def value(side):
            s = side[key]
            return f"{s['median']:.0f}{unit} ({s['min']:.0f}-{s['max']:.0f})" if s else "-"

        return value

    row("", lambda side: "before" if side is before else "after")
    row("Success", lambda side: f"{side['succeeded']} of {side['counted']}")
    row("Steps", spread("steps"))
    row("Time", spread("duration", " s"))
    for kind, title in STRUGGLES.items():
        row(title, lambda side, kind=kind: _times(side["struggles"][kind]))
    row("Left out", lambda side: str(len(side["left_out"])))
    source = (
        f"{report['expect_text']!r} was on the last screen"
        if report["success_from"] == "screen"
        else "reported by the agent, not checked (see --expect-text)"
    )
    lines += [
        "",
        f"Success means: {source}.",
        "Steps and time are the median and range of successful runs.",
        "Failed to Changed are counted in all runs, and are not tested for chance.",
    ]
    verdict = report["verdict"]
    name = {
        "better": "Better",
        "worse": "Worse",
        "unclear": "Can't tell",
        "no_difference_found": "No difference found",
    }[verdict["result"]]
    lines += ["", f"Verdict   {name}: {verdict['why']}"]
    if "plausible_gap" in verdict:
        low, high = (abs(end) * 100 for end in verdict["plausible_gap"])
        lines += [
            "          The true success rate after the change could still be up to",
            f"          {low:.0f} points lower or {high:.0f} points higher.",
        ]
    lines.append("          This covers success only, not steps or time.")
    for effort in report["effort"]:
        took = {
            ("steps", "more"): "more steps",
            ("steps", "less"): "fewer steps",
            ("duration", "more"): "more time",
            ("duration", "less"): "less time",
        }[effort["measure"], effort["after_took"]]
        lines.append(
            f"          Successful after runs usually took {took} (p = {effort['chance']:.2g})."
        )
    if report["warnings"]:
        lines += ["", "Warnings", *(f"  {w}" for w in report["warnings"])]
    if after["failed"]:
        lines += [
            "",
            "Where failed after runs first differed from a similar successful before run",
            *_describe_differences(report["differences"]),
        ]
    lines += _describe_struggles({"before": before["struggled"], "after": after["struggled"]})
    for title, key, text in (
        ("Check these runs", "notes", "note"),
        ("Left out", "left_out", "why"),
    ):
        items = [
            f"  {name:7} {i['run_id']}  {i[text]}"
            for name, side in (("before", before), ("after", after))
            for i in side[key]
        ]
        if items:
            lines += ["", title, *items]
    return "\n".join(lines)


def _times(struggle: dict) -> str:
    count, runs = struggle["count"], struggle["runs"]
    return f"{count} (in {runs} run{'s' * (runs != 1)})" if count else "0"


def _describe_struggles(sides: dict[str, list[dict]]) -> list[str]:
    everything = [(side, s) for side, struggles in sides.items() for s in struggles]
    if not everything:
        return []
    lines = ["", "Worth a look (see `droidtape show` for the steps)"]
    for side, s in everything[:SHOWN]:
        what = s["what"] if len(s["what"]) <= 90 else s["what"][:87] + "..."
        lines.append(f"  {side:7} {s['run_id']}  step {s['step']}: {what}")
    if len(everything) > SHOWN:
        lines.append(f"  and {len(everything) - SHOWN} more; use --json to see them all")
    return lines


def _describe_differences(differences: list[dict]) -> list[str]:
    if not differences:
        return ["  Unknown, because no before run succeeded."]
    groups: dict[str, list[str]] = {}
    for d in differences:
        if d["did"] and d["instead_of"]:
            text = f"step {d['step']}: {d['did']}, instead of {d['instead_of']}"
        elif d["did"]:
            text = f"step {d['step']}: carried on with {d['did']}, instead of finishing"
        elif d["instead_of"]:
            text = f"stopped after step {d['after_step']}, instead of {d['instead_of']}"
        else:
            text = "no difference: the same actions led to a different result"
        groups.setdefault(text, []).append(d["run_id"])
    counts = Counter({text: len(runs) for text, runs in groups.items()})
    lines = []
    for text, count in counts.most_common():
        lines.append(f"  {count} of {len(differences)}  {text}")
        lines.append(f"          {', '.join(groups[text])}")
    return [*lines, "  This is a clue, not proof of the cause."]

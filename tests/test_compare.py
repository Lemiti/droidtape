import json
from itertools import combinations

import pytest
from simulated import SimulatedDevice
from test_droidtape import drive

from droidtape.cli import main
from droidtape.compare import Action, chance, compare, plausible_gap, rank_chance
from droidtape.recording import Recorder, list_runs

DEVICE = {"serial": "sim", "model": "Simulated", "android_version": "9", "sdk": 28}
KEYS = {"4": (0, 0), "7": (100, 0), "x": (200, 0), "+": (300, 0), "=": (400, 0)}
RIGHT, WRONG = "47x=", "47+="


def screen(result=""):
    keys = "".join(
        f'<node class="B" text="{k}" clickable="true" bounds="[{x},{y}][{x + 90},{y + 90}]"/>'
        for k, (x, y) in KEYS.items()
    )
    return f'<h><node class="T" text="{result}" bounds="[0,500][90,590]"/>{keys}</h>'


def record(
    folder,
    keys=RIGHT,
    shows="1,081",
    outcome="success",
    status="completed",
    task="Multiply 47 by 23",
    app="calc",
    by_point=False,
    shift=0,
    **options,
):
    """Record a run that presses calculator keys, then shows a result."""
    run = Recorder(folder, task=task, device=options.pop("device", DEVICE), **options)

    def look(tree):
        run.observation(
            started=0,
            screen={"app": app, "width": 720},
            screenshot=None,
            tree=tree,
            screenshot_shown=False,
        )

    look(screen())
    for key in keys:
        x, y = KEYS[key][0] + 45 + shift, KEYS[key][1] + 45
        element = (
            None
            if by_point
            else {"type": "B", "text": key, "description": "", "resource_id": "", "label": ""}
        )
        run.action(started=0, name="tap", params={"element": element, "x": x, "y": y})
        look(screen(shows if key == "=" else ""))
    if status:
        run.end(status, outcome=outcome, reason="why")
    return run.run_id


@pytest.fixture(autouse=True)
def skip_syncing(monkeypatch):
    """Durability is tested elsewhere, and syncing hundreds of small files is slow."""
    monkeypatch.setattr("os.fsync", lambda _: None)


@pytest.fixture
def folders(tmp_path):
    return tmp_path / "before", tmp_path / "after"


def fill(folders, good_before, bad_before, good_after, bad_after):
    for folder, good, bad in (
        (folders[0], good_before, bad_before),
        (folders[1], good_after, bad_after),
    ):
        for _ in range(good):
            record(folder)
        for _ in range(bad):
            record(folder, WRONG, shows="70", outcome="failure")


def test_chance_matches_known_values():
    assert chance(3, 3, 0, 3) == pytest.approx(0.1)
    assert chance(4, 4, 0, 4) == pytest.approx(2 / 70)
    assert chance(9, 10, 5, 10) == pytest.approx(0.1409, abs=1e-4)
    assert chance(5, 5, 7, 7) == chance(0, 5, 0, 7) == 1


@pytest.mark.parametrize(
    "a, b",
    [
        ([1, 2, 3, 4], [5, 6, 7, 8]),
        ([5, 5, 5, 6], [6, 6, 6, 6]),
        ([1, 9, 9], [2, 2, 3, 9, 9, 10]),
        ([3, 3], [3, 3, 3]),
        ([8.5, 1.25, 7], [2.5, 2.5]),
    ],
)
def test_rank_chance_matches_trying_every_split(a, b):
    def gap(chosen):
        inside = [everyone[i] for i in chosen]
        outside = [v for i, v in enumerate(everyone) if i not in chosen]
        return abs(sum((x > y) - (x < y) for x in inside for y in outside))

    everyone = a + b
    splits = list(combinations(range(len(everyone)), len(a)))
    expected = sum(gap(s) >= gap(range(len(a))) for s in splits) / len(splits)
    assert rank_chance(a, b) == pytest.approx(expected)
    assert rank_chance(b, a) == pytest.approx(expected)


def test_plausible_gap_matches_known_values():
    # The first is a published example: Newcombe (1998), 56/70 against 48/80.
    assert plausible_gap(48, 80, 56, 70) == pytest.approx((0.0524, 0.3339), abs=1e-4)
    assert plausible_gap(0, 10, 10, 10) == pytest.approx((0.6075, 1.0), abs=1e-4)
    assert plausible_gap(10, 10, 10, 10) == pytest.approx((-0.2775, 0.2775), abs=1e-4)


@pytest.mark.parametrize(
    "counts, result, why",
    [
        ((5, 0, 0, 5), "worse", "unusual by chance"),
        ((0, 5, 5, 0), "better", "unusual by chance"),
        ((3, 0, 0, 3), "unclear", "too few runs"),
        ((4, 1, 2, 3), "unclear", "could be chance"),
        ((4, 0, 4, 0), "no_difference_found", "equally often"),
        ((2, 2, 2, 2), "no_difference_found", "equally often"),
        ((3, 0, 3, 0), "unclear", "too few runs"),
    ],
)
def test_verdict(folders, counts, result, why):
    fill(folders, *counts)
    verdict = compare(*folders)["verdict"]
    assert verdict["result"] == result and why in verdict["why"]


def test_screen_is_believed_over_the_agent(folders):
    record(folders[0])
    lied = record(folders[1], WRONG, shows="11,081")
    modest = record(folders[1], outcome="failure")
    left = record(folders[1], outcome=None, status="aborted")
    assert compare(*folders)["after"]["succeeded"] == 1
    after = compare(*folders, expect_text="1,081")["after"]
    assert (after["succeeded"], after["counted"]) == (2, 3)
    notes = {n["run_id"]: n["note"] for n in after["notes"]}
    assert "said it succeeded" in notes[lied]
    assert "reported failure" in notes[modest]
    assert "never called end_run" in notes[left]


@pytest.mark.parametrize(
    "shown, expected, found",
    [
        ("1,081", "1,081", True),
        ("= 1,081.", "1,081", True),
        ("Total: DONE now", "done  now", True),
        ("11,081", "1,081", False),
        ("1,081,000", "1,081", False),
        ("1,081.5", "1,081", False),
        ("5,081", "081", False),
        ("undone", "done", False),
    ],
)
def test_expected_text_matches_whole_words(folders, shown, expected, found):
    record(folders[0], shows=shown)
    record(folders[1])
    assert compare(*folders, expect_text=expected)["before"]["succeeded"] == found


def test_runs_that_say_nothing_about_the_agent_are_left_out(folders):
    record(folders[0])
    record(folders[1])
    cut = record(folders[1], outcome=None, status="errored")
    rest = record(folders[1], continues=cut)
    crashed = record(folders[1], outcome=None, status=None)
    silent = record(folders[1], outcome=None)
    chosen = record(folders[1])
    broken = record(folders[1])
    (folders[1] / broken / "events.jsonl").write_text("{}\n")
    after = compare(*folders, exclude=[chosen])["after"]
    assert (after["succeeded"], after["counted"]) == (1, 1)
    assert {o["run_id"] for o in after["left_out"]} == {cut, rest, crashed, silent, chosen, broken}


def test_quitting_counts_as_failure_and_calls_are_flagged(folders):
    record(folders[0], app="com.samsung.android.incallui")
    record(folders[1], outcome=None, status="aborted", app="com.samsung.android.incallui")
    report = compare(*folders)
    assert report["after"]["counted"] == 1 and report["after"]["succeeded"] == 0
    assert "phone call" in report["after"]["notes"][0]["note"]
    assert not report["before"]["notes"]


def test_finds_where_failed_runs_went_wrong(folders):
    record(folders[0], "74x=")
    similar = record(folders[0])
    runs = [record(folders[1], keys, outcome="failure") for keys in (WRONG, "47", "47x==", RIGHT)]
    found = {d["run_id"]: d for d in compare(*folders)["differences"]}
    wrong, short, long, same = (found[run] for run in runs)
    assert wrong["compared_with"] == similar
    assert (wrong["step"], wrong["did"], wrong["instead_of"]) == (3, "tap '+'", "tap 'x'")
    assert (short["did"], short["after_step"], short["instead_of"]) == (None, 2, "tap 'x'")
    assert (long["step"], long["did"], long["instead_of"]) == (5, "tap '='", None)
    assert same["did"] is None and same["instead_of"] is None


def test_taps_match_by_what_was_tapped(folders):
    record(folders[0])
    record(folders[1], by_point=True, shift=40, outcome="failure")
    [difference] = compare(*folders)["differences"]
    assert difference["did"] is None and difference["instead_of"] is None


def test_actions_without_elements_match_within_limits():
    def swipe(x1, y1, x2, y2):
        params = {"x1": x1, "y1": y1, "x2": x2, "y2": y2, "duration": 0.3}
        return Action(1, "swipe", params, False)

    def tap(x):
        return Action(1, "tap", {}, False, point=(x, 0), width=720)

    up = swipe(300, 1000, 300, 400)
    assert up.is_same(swipe(200, 900, 210, 400)) and up.describe() == "swipe up"
    assert not up.is_same(swipe(300, 400, 300, 1000))
    assert not up.is_same(swipe(300, 1000, 300, 900))
    assert tap(100).is_same(tap(130)) and not tap(100).is_same(tap(150))
    typed = [Action(1, "type_text", {"text": t}, False) for t in ("a", "a", "b")]
    assert typed[0].is_same(typed[1]) and not typed[0].is_same(typed[2])


@pytest.mark.parametrize(
    "runs, before, after, expected",
    [
        (4, "47x=", "4477x=", "more"),
        (4, "4477x=", "47x=", "less"),
        (3, "47x=", "4477x=", None),
        (4, "47x=", "47x=", None),
    ],
)
def test_reports_clear_differences_in_steps(folders, capsys, runs, before, after, expected):
    for _ in range(runs):
        record(folders[0], before)
        record(folders[1], after)
    report = compare(*folders)
    steps = [e["after_took"] for e in report["effort"] if e["measure"] == "steps"]
    assert steps == ([expected] if expected else [])
    assert main(["compare", *map(str, folders)]) == 0
    text = capsys.readouterr().out
    assert "covers success only" in text
    wording = {"more": "usually took more steps", "less": "usually took fewer steps"}
    assert [e for e, words in wording.items() if words in text] == steps


def test_equal_success_says_how_far_apart_the_groups_could_be(folders, capsys):
    fill(folders, 10, 0, 10, 0)
    assert main(["compare", *map(str, folders)]) == 0
    text = capsys.readouterr().out
    assert "Verdict   No difference found" in text
    assert "28 points lower or 28 points higher" in text


def test_reports_usual_difference_in_steps_even_if_some_runs_overlap(folders):
    for extra in (0, 0, 1, 2, 3, 4, 5, 6):  # ranges overlap, as in a real Haiku and Sonnet trial
        record(folders[0], "4" * extra + RIGHT)
        record(folders[1])
    [steps] = [e for e in compare(*folders)["effort"] if e["measure"] == "steps"]
    assert steps["after_took"] == "less" and steps["chance"] < 0.05


def test_small_difference_in_steps_is_not_reported(folders):
    for keys in ("47x=", "47x=", "47x=", "4477x="):
        record(folders[0], keys)
        record(folders[1], "4477x=")
    assert not [e for e in compare(*folders)["effort"] if e["measure"] == "steps"]


def test_refuses_to_mix_tasks(folders):
    record(folders[0], task="Multiply 47 by 23.")
    record(folders[1], task="multiply  47 by 23")
    assert compare(*folders)["after"]["counted"] == 1
    record(folders[1], task="Open settings")
    with pytest.raises(ValueError, match="Open settings"):
        compare(*folders)
    assert compare(*folders, any_task=True)["after"]["counted"] == 2


def test_warns_when_conditions_differ(folders):
    record(folders[0], metadata={"model": "a"})
    record(folders[0], metadata={"model": "b"})
    record(folders[1], device=DEVICE | {"model": "Other"}, allowed_apps=["calc"])
    warnings = " ".join(compare(*folders)["warnings"])
    assert "Other" in warnings and "calc" in warnings and "more than one model: a, b" in warnings


def test_cli(folders, tmp_path, capsys):
    where = [str(f) for f in folders]
    assert main(["compare", *where]) == 2
    fill(folders, 5, 0, 0, 5)
    assert main(["compare", *where, "--expect-text", "1,081"]) == 0
    text = capsys.readouterr().out
    assert "5 of 5                0 of 5" in text and "Verdict   Worse" in text
    assert "5 of 5  step 3: tap '+', instead of tap 'x'" in text
    assert main(["compare", *where, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["verdict"]["result"] == "worse"
    assert main(["compare", where[0], where[0]]) == 2
    assert main(["compare", *where, "--exclude", "nope"]) == 2
    assert main(["compare", *where, "--expect-text", " "]) == 2


def test_compares_runs_recorded_through_the_server(tmp_path):
    for name in ("before", "after"):
        drive(
            tmp_path / name,
            [
                ("start_run", {"task": "save it"}),
                ("observe", {}),
                ("tap", {"element": 1}),
                ("press_key", {"key": "back"}),
                ("end_run", {"outcome": "success"}),
            ],
            SimulatedDevice(),
        )
    before, after = tmp_path / "before" / "runs", tmp_path / "after" / "runs"
    assert len(list_runs(before)) == 1
    report = compare(before, after, expect_text="save")
    assert report["before"]["succeeded"] == report["after"]["succeeded"] == 1


def test_going_home_at_the_end_does_not_hide_the_result(tmp_path):
    result = '<h><node package="calc" text="1,081" bounds="[0,0][9,9]"/></h>'
    for name, last in (
        ("before", []),
        ("after", [("press_key", {"key": "home"})]),
        ("back", [("press_key", {"key": "back"})]),
    ):
        device = SimulatedDevice(result)

        def leave(key, device=device):
            device.tree = result.replace("1,081", "Clock")

        device.press_key = leave
        drive(
            tmp_path / name,
            [
                ("start_run", {"task": "t"}),
                ("observe", {}),
                *last,
                ("end_run", {"outcome": "success"}),
            ],
            device,
        )
    runs = {name: tmp_path / name / "runs" for name in ("before", "after", "back")}
    report = compare(runs["before"], runs["after"], expect_text="1,081")
    assert report["before"]["succeeded"] == report["after"]["succeeded"] == 1
    assert compare(runs["before"], runs["back"], expect_text="1,081")["after"]["succeeded"] == 0


FIELD = (
    '<node class="EditText" text="{}" resource-id="app:id/{}" clickable="true" focused="true"'
    ' bounds="[0,0][9,9]"/>'
)


def type_in(folder, *moves, field="input", start=""):
    """Record a run from pairs of a key and the text it leaves in the field."""
    run = Recorder(folder, task="t", device=DEVICE)

    def look(text, name=field):
        run.observation(
            started=0,
            screen={"app": "calc", "width": 720},
            screenshot=None,
            tree=f"<h>{FIELD.format(text, name)}</h>",
            screenshot_shown=False,
        )

    look(start)
    for key, text, *other in moves:
        element = {
            "type": "B",
            "text": key,
            "description": "",
            "label": "",
            "resource_id": "app:id/bt_clear" if key == "Effacer" else "app:id/key",
        }
        run.action(started=0, name="tap", params={"element": element, "x": 1, "y": 1})
        look(text, *other)
    run.end("completed", outcome="success")


@pytest.mark.parametrize(
    "start, moves, cleared",
    [
        ("1", [("C", ""), ("5", "5")], []),  # the app filled in the 1
        ("1", [("7", "71"), ("C", ""), ("5", "5")], ["71"]),
        ("", [("2", "2"), ("8", "28"), ("Effacer", ""), ("2", "2")], ["28"]),
        ("", [("1", "108"), ("1", "1,081"), ("Backspace", "108"), ("Backspace", "10")], ["1,081"]),
        ("", [("h", "hi"), ("Send", "")], []),  # sending a message empties the field too
        ("", [("3", "3"), ("=", "9"), ("C", "")], []),  # a result, not something it typed
        ("", [("5", "5"), ("Next", "1", "other"), ("C", "", "other")], []),
    ],
)
def test_counts_only_entries_the_agent_typed_and_erased(folders, start, moves, cleared):
    type_in(folders[0], ("5", "5"))
    type_in(folders[1], *moves, start=start)
    report = compare(*folders)
    assert [s["what"] for s in report["after"]["struggled"]] == [f"cleared {t!r}" for t in cleared]
    assert report["before"]["struggles"]["cleared"] == {"count": 0, "runs": 0}


def test_counts_repeated_work_but_not_scrolling(folders, tmp_path):
    record(folders[0], "4" * 12 + "7x=")
    record(folders[1], "47x+=" + "7" + "47x+=")
    record(folders[1], "47x=47x=")  # too short to tell from a routine
    report = compare(*folders)
    assert not report["before"]["struggles"]["repeated"]["count"]
    [again] = report["after"]["struggled"]
    assert (again["kind"], again["step"]) == ("repeated", 7)
    assert "repeated 5 earlier actions, from tap '4' to tap '='" in again["what"]


def test_failed_actions_are_counted_and_listed(folders, capsys):
    record(folders[0])
    for blocked in (True, False):
        run = Recorder(folders[1], task="Multiply 47 by 23", device=DEVICE)
        for _ in range(15):
            run.action(
                started=0,
                name="tap",
                params={"element": 4, "x": None, "y": None},
                error="gone",
                blocked=blocked,
            )
        run.end("completed", outcome="success")
    assert main(["compare", *map(str, folders)]) == 0
    out = capsys.readouterr().out
    assert "Failed    0                     15 (in 1 run)" in out
    assert "step 1: tap failed: gone" in out and "and 3 more" in out


def login(folder, *steps, page="Resend in {} s"):
    """Record a run on a page whose countdown ticks, from pairs of an action and its text."""
    run = Recorder(folder, task="t", device=DEVICE)

    def look(number):
        text = page.format(60 - number)
        run.observation(
            started=0,
            screen={"app": "web", "width": 720},
            screenshot=None,
            screenshot_shown=False,
            tree=f'<h><node class="T" text="{text}" bounds="[0,500][90,590]"/></h>',
        )

    look(0)
    for number, name in enumerate(steps, 1):
        params = (
            {"seconds": 5}
            if name == "wait"
            else {
                "element": {
                    "type": "B",
                    "text": name,
                    "description": "",
                    "resource_id": "",
                    "label": "",
                },
                "x": 1,
                "y": 1,
            }
        )
        run.action(started=0, name="wait" if name == "wait" else "tap", params=params)
        look(number)
    run.end("aborted", reason="step limit")


@pytest.mark.parametrize(
    "steps, page, stuck",
    [
        (
            ["Submit", "wait"] * 4,
            "Resend in {} s",
            ["tap 'Submit' again on the same screen, 4 times"],
        ),
        (
            ["Code", "Submit"] * 3,
            "Resend in 0:{}",
            ["tap 'Code' again on the same screen, 3 times"],
        ),
        (["Submit", "wait"] * 2, "Resend in {} s", []),  # trying once more is reasonable
        (["wait"] * 6, "Loading", []),
        (["More"] * 6, "Quantity {}", []),  # each tap made progress
    ],
)
def test_reports_agents_stuck_on_one_screen(folders, steps, page, stuck):
    login(folders[0], "Submit")
    login(folders[1], *steps, page=page)
    report = compare(*folders)
    assert not report["before"]["struggled"]
    found = report["after"]["struggled"]
    assert [s["kind"] for s in found] == ["stuck"] * len(stuck)
    assert all(s["what"].startswith(w) for s, w in zip(found, stuck, strict=True))


@pytest.mark.parametrize(
    "stable, then, changed",
    [
        (True, "8×3", ["'8×37' became '8×3', no action recorded"]),
        (True, "8×37", []),
        (False, "8×3", []),  # the last action may still have been taking effect
    ],
)
def test_reports_text_that_changed_without_the_agent(folders, stable, then, changed):
    record(folders[0], task="t")
    run = Recorder(folders[1], task="t", device=DEVICE)
    seen = {"app": "calc", "width": 720}
    run.action(started=0, name="type_text", params={"text": "8×37"})
    run.settled({"changed": True, "stable": stable, "duration": 1})
    run.observation(
        started=0,
        screen=seen,
        screenshot=None,
        screenshot_shown=False,
        tree=f"<h>{FIELD.format('8×37', 'input')}</h>",
    )
    run.screen_before_action(screen=seen, tree=f"<h>{FIELD.format(then, 'input')}</h>")
    run.action(started=0, name="press_key", params={"key": "enter"})
    run.end("completed", outcome="success")
    assert [s["what"] for s in compare(*folders)["after"]["struggled"]] == changed


def test_flags_an_answer_that_was_there_from_the_start(folders):
    record(folders[0], task="t")
    for text in ("42", "41"):
        type_in(folders[1], ("=", "42"), start=text)
    after = compare(*folders, expect_text="42")["after"]
    assert after["succeeded"] == 2
    [note] = after["notes"]
    assert "already on the first screen" in note["note"]

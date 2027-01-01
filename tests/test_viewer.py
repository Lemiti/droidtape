import json
import threading
from http.client import HTTPConnection

import pytest
from simulated import JPEG
from test_droidtape import drive

from droidtape.recording import Recorder
from droidtape.viewer import ViewerServer


@pytest.fixture
def viewer(tmp_path):
    _, [run] = drive(
        tmp_path,
        [
            ("start_run", {"task": "<b>x</b>"}),
            ("observe", {}),
            ("tap", {"element": 1}),
            ("end_run", {"outcome": "success"}),
        ],
    )
    (tmp_path / "secret.jpg").write_bytes(b"secret")
    broken = tmp_path / "runs" / "broken"
    broken.mkdir()
    (broken / "events.jsonl").write_text("not json\n")
    with ViewerServer(tmp_path / "runs", 0) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def get(path, host=None):
            connection = HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
            connection.request("GET", path, headers={"Host": host} if host else {})
            response = connection.getresponse()
            body = response.read()
            connection.close()
            return response, body

        yield get, run, server
        server.shutdown()


def test_viewer_serves_runs_screens_and_elements(viewer):
    get, run, _ = viewer
    listed = json.loads(get("/api/runs")[1])
    assert {r["status"] for r in listed} == {"completed", "unreadable"}
    base = f"/api/runs/{run['run_id']}"
    seen = json.loads(get(base)[1])["steps"][0]["observations"][0]
    assert get(f"{base}/{seen['screenshot']}")[1] == JPEG
    assert json.loads(get(f"{base}/{seen['tree']}")[1])[0]["text"] == "Save"
    assert get("/api/runs/broken")[0].status == 500


def test_viewer_is_local_and_confined_to_runs(viewer):
    get, run, server = viewer
    assert server.server_address[0] == "127.0.0.1"
    assert get("/api/runs", host="evil.example")[0].status == 403
    assert get("/api/runs", host="localhost:1")[0].status == 200
    base = f"/api/runs/{run['run_id']}"
    for path in (
        "/api/runs/../secret.jpg",
        f"{base}/screens/../../../secret.jpg",
        f"{base}/screens/%2e%2e/secret.jpg",
        f"{base}/events.jsonl",
        "/../cli.py",
        "/api/runs/missing",
        f"{base}/screens/99999.jpg",
    ):
        assert get(path)[0].status == 404, path


def test_page_loads_nothing_from_elsewhere(viewer):
    get, _, _ = viewer
    for path in ("/", "/app.js", "/style.css"):
        response, body = get(path)
        assert response.status == 200
        assert "default-src 'none'" in response.headers["Content-Security-Policy"]
        assert b"https://" not in body and b"innerHTML" not in body


def test_viewer_flags_steps_and_survives_missing_screens(viewer):
    get, run, server = viewer
    recorder = Recorder(server.runs_dir, task="t", device={})
    seen = {"app": "calc", "width": 720, "height": 1480}

    def field(text):
        return (
            f'<h><node class="EditText" text="{text}" clickable="true" focused="true" '
            'bounds="[0,0][9,9]"/></h>'
        )

    for text in ("8×37", "8×3"):
        recorder.observation(
            started=0, screen=seen, screenshot=JPEG, tree=field(text), screenshot_shown=False
        )
    recorder.screen_before_action(screen=seen, tree=field("8×"))
    recorder.action(started=0, name="press_key", params={"key": "enter"})
    recorder.end("completed", outcome="success")
    path = f"/api/runs/{recorder.run_id}"
    found = json.loads(get(path)[1])["struggles"]
    assert [(s["kind"], s["step"], s["look"], s["seen"]) for s in found] == [
        ("changed", 1, 0, True),
        ("changed", 1, 1, False),
    ]
    assert json.loads(get(f"/api/runs/{run['run_id']}")[1])["struggles"] == []
    next((recorder.path / "trees").iterdir()).unlink()
    response, body = get(path)
    assert response.status == 200 and json.loads(body)["struggles"] == []

"""SPIKE, throwaway: record an agent's run by sitting between it and an MCP server.

Usage: record_proxy.py RUN_DIR ACTION_TOOL[,ACTION_TOOL...] -- SERVER_COMMAND...

Speaks newline-delimited JSON-RPC (MCP stdio) and forwards every line unchanged.
Each tool call is appended to RUN_DIR/events.jsonl and fsynced before its result is
forwarded, so a crash loses at most the call in flight. Recordings are unredacted.
"""

import json
import os
import subprocess
import sys
import threading
import time


def load_events(path):
    """Read an event log, ignoring a final line cut short by a crash."""
    events = []
    with open(path, "rb") as f:
        for line in f:
            if not line.endswith(b"\n"):
                break
            events.append(json.loads(line))
    return events


def derive_steps(events):
    """Group calls into steps (FR-REC-010): each action ends a step."""
    steps, observations = [], []
    for e in events:
        if e["type"] != "call":
            continue
        if e["is_action"]:
            steps.append({"observations": observations, "action": e})
            observations = []
        else:
            observations.append(e)
    if observations:
        steps.append({"observations": observations, "action": None})
    return steps


def is_complete(events):
    return bool(events) and events[-1]["type"] == "end"


def main():
    split = sys.argv.index("--")
    run_dir, actions = sys.argv[1], set(sys.argv[2].split(","))
    os.makedirs(run_dir, mode=0o700)
    log = open(os.path.join(run_dir, "events.jsonl"), "ab")
    lock = threading.Lock()
    pending = {}

    def write(event):
        with lock:
            log.write(json.dumps(event).encode() + b"\n")
            log.flush()
            os.fsync(log.fileno())

    server = subprocess.Popen(sys.argv[split + 1 :], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    write({"type": "start", "time": time.time()})

    def client_to_server():
        for line in sys.stdin.buffer:
            try:
                msg = json.loads(line)
            except ValueError:
                msg = None
            if isinstance(msg, dict) and msg.get("method") == "tools/call":
                pending[msg["id"]] = (time.time(), msg["params"])
            server.stdin.write(line)
            server.stdin.flush()
        server.stdin.close()

    threading.Thread(target=client_to_server, daemon=True).start()
    for line in server.stdout:
        try:
            msg = json.loads(line)
        except ValueError:
            msg = None
        if isinstance(msg, dict) and "method" not in msg and msg.get("id") in pending:
            started, params = pending.pop(msg["id"])
            write(
                {
                    "type": "call",
                    "time": started,
                    "duration": time.time() - started,
                    "tool": params["name"],
                    "arguments": params.get("arguments", {}),
                    "is_action": params["name"] in actions,
                    "result": msg.get("result"),
                    "error": msg.get("error"),
                }
            )
        sys.stdout.buffer.write(line)
        sys.stdout.buffer.flush()
    code = server.wait()
    write({"type": "end", "time": time.time(), "server_exit": code})


if __name__ == "__main__":
    main()

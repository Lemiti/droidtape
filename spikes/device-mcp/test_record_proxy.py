"""Runs without a device: python3 -m unittest discover spikes/device-mcp"""

import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest

import record_proxy as rp

HERE = os.path.dirname(os.path.abspath(__file__))
FAKE_SERVER = """
import json, sys
for line in sys.stdin:
    m = json.loads(line)
    result = {"echo": m["params"]["name"]}
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": result}), flush=True)
"""


class ProxyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        run = os.path.join(self.tmp.name, "run")
        self.log = os.path.join(run, "events.jsonl")
        self.proxy = subprocess.Popen(
            [
                sys.executable,
                os.path.join(HERE, "record_proxy.py"),
                run,
                "tap",
                "--",
                sys.executable,
                "-c",
                FAKE_SERVER,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(self.proxy.stdout.close)

    def call(self, i, tool):
        msg = {"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": tool}}
        self.proxy.stdin.write(json.dumps(msg) + "\n")
        self.proxy.stdin.flush()
        return json.loads(self.proxy.stdout.readline())

    def test_steps_and_clean_end(self):
        for i, tool in enumerate(["see", "see", "tap", "tap", "see"]):
            self.assertEqual(self.call(i, tool)["result"]["echo"], tool)
        self.proxy.stdin.close()
        self.proxy.wait(10)
        events = rp.load_events(self.log)
        self.assertTrue(rp.is_complete(events))
        shape = [(len(s["observations"]), bool(s["action"])) for s in rp.derive_steps(events)]
        self.assertEqual(shape, [(2, True), (0, True), (1, False)])

    def test_kill_keeps_finished_steps(self):
        self.call(1, "see")
        self.call(2, "tap")
        self.proxy.send_signal(signal.SIGKILL)
        self.proxy.wait(10)
        self.proxy.stdin.close()
        with open(self.log, "ab") as f:
            f.write(b'{"type": "call", "tr')
        events = rp.load_events(self.log)
        self.assertFalse(rp.is_complete(events))
        self.assertEqual(len(rp.derive_steps(events)), 1)


if __name__ == "__main__":
    unittest.main()

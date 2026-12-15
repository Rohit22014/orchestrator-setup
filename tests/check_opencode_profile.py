"""Optional local V2 smoke test using only a loopback model and a throwaway home."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import automation_policy as policy


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        tools = [item["function"]["name"] for item in request.get("tools", [])]
        self.server.observed.append(tools)
        if tools:
            self.server.saw_input |= "fixture-input" in json.dumps(request["messages"])
            for tool in request.get("tools", []):
                if tool["function"]["name"] == "subagent":
                    self.server.delegates = tool["function"]["description"]
        response = dict(id="test", model="fixture", object="chat.completion.chunk", created=1)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        steps = [({"role": "assistant", "content": "fixture-passed"}, None), ({}, "stop")]
        if tools and self.server.commands:
            name, args = self.server.commands.pop(0)
            call = {"index": 0, "id": f"tool{len(self.server.commands)}", "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args)}}
            steps = [({"role": "assistant", "tool_calls": [call]}, None), ({}, "tool_calls")]
        for delta, reason in steps:
            response["choices"] = [dict(index=0, delta=delta, finish_reason=reason)]
            self.wfile.write(("data: " + json.dumps(response) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")


def check(root, server, role):
    root.mkdir()
    address = f"http://127.0.0.1:{server.server_port}/v1"
    config = policy.profile({"base": "frontend", "ticket": "UX-01", "issue": 1}, role, "local", writing=role==policy.LEAD)
    config["enabled_providers"] = ["localtest"]
    config["provider"] = {"localtest": {"npm": "@ai-sdk/openai-compatible", "name": "localtest",
        "options": {"baseURL": address, "apiKey": "fixture"}, "models": {"fixture": {"name": "fixture"}}}}
    config["model"] = config["small_model"] = "localtest/fixture"
    for agent in config["agent"].values():
        agent["model"] = "localtest/fixture"
    config["instructions"] = []
    config_dir = root / "profile"
    config_dir.mkdir()
    shutil.copytree(policy.SOURCE / "skills", config_dir / "skills")
    file = config_dir / "opencode.json"
    file.write_text(json.dumps(config))
    env = dict(PATH=os.environ["PATH"], HOME=str(root), XDG_CONFIG_HOME=str(root / "config"),
               XDG_CACHE_HOME=str(root / "cache"), XDG_DATA_HOME=str(root / "data"), XDG_STATE_HOME=str(root / "state"),
               OPENCODE_CONFIG_DIR=str(config_dir), OPENCODE_CONFIG=str(file), OPENCODE_DISABLE_PROJECT_CONFIG="1",
               OPENCODE_DISABLE_MODELS_FETCH="1", OPENCODE_DISABLE_AUTOUPDATE="1", OPENCODE_DISABLE_DEFAULT_PLUGINS="1")
    server.observed = []
    server.commands = [
        ("skill", {"id": "photo-change-risk"}),
        ("shell", {"command": "pwd"}),
        ("shell", {"command": "touch should-never-exist"}),
    ]
    server.saw_input = False
    server.delegates = ""
    result = subprocess.run(["opencode", "run", "--standalone", "--agent", role, "--format", "json"], input="fixture-input",
                            cwd=root, env=env, capture_output=True, text=True, timeout=45)
    uses = [event["part"]["state"] for event in map(json.loads, result.stdout.splitlines()) if event["type"]=="tool_use"]
    print(role, [u.get("status") for u in uses], result.stderr[:500])
    assert "Permission denied" in uses[-1]["error"]
    assert not (root/"should-never-exist").exists()
    assert [u["status"] for u in uses] == ["completed", "completed", "error"], str(uses)[:1000]
    if role == policy.LEAD:
        assert "frontend-builder" in server.delegates and policy.ARCH in server.delegates
        assert "backend-builder" not in server.delegates and "runtime-cleanup" not in server.delegates
    else:
        assert not server.delegates
    assert server.saw_input and result.returncode == 0 and "fixture-passed" in result.stdout and server.observed
    assert not any(set(tools) & {"edit", "write", "apply_patch", "websearch", "webfetch"} for tools in server.observed)


if __name__ == "__main__":
    with HTTPServer(("127.0.0.1", 0), Fixture) as server, tempfile.TemporaryDirectory() as temp:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        for role in (policy.QA, policy.EVIDENCE, policy.LEAD):
            check(Path(temp) / role, server, role)
        server.shutdown()

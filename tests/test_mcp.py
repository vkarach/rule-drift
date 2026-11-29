"""`ruledrift mcp` speaks enough MCP for an agent: initialize, list tools, call check and explain."""
import io
import json
import subprocess
import sys
from pathlib import Path

from ruledrift import mcp_server
from ruledrift.model import Report

PATCH_B = str(Path(__file__).resolve().parent.parent / "examples" / "telecom_roaming" / "patch_b")
PATCH_A = PATCH_B[:-1] + "a"


def _call(name, **arguments):
    return mcp_server.handle({"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                              "params": {"name": name, "arguments": arguments}})["result"]


def test_handshake_and_tool_list():
    init = mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                              "params": {"protocolVersion": "2025-03-26"}})
    assert init["result"]["protocolVersion"] == "2025-03-26" and "tools" in init["result"]["capabilities"]
    assert mcp_server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    names = [t["name"] for t in mcp_server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]]
    assert names == ["check", "explain"]


def test_check_gives_text_and_data():
    blocked = _call("check", path=PATCH_B)
    data = blocked["structuredContent"]
    assert not blocked["isError"] and data["verdict"] == "BLOCKED" and len(data["problems"]) == 1
    problem = data["problems"][0]
    assert {c["symbol"] for c in problem["copies"]} == {"portal_activate", "api_activate", "batch_activate"}
    assert "RULEDRIFT BLOCKED" in blocked["content"][0]["text"]
    assert _call("check", path=PATCH_A)["structuredContent"]["verdict"] == "PASSED"


def test_explain_one_problem_by_id_prefix():
    problem_id = _call("check", path=PATCH_B)["structuredContent"]["problems"][0]["id"]
    detail = _call("explain", path=PATCH_B, id=problem_id[:6])
    assert detail["structuredContent"]["id"] == problem_id and "tenure_days" in detail["content"][0]["text"]
    assert _call("explain", path=PATCH_B, id="nope")["isError"] is True


def test_check_reports_incomplete_analysis_in_text_and_data(tmp_path, monkeypatch):
    reason = "rules.py:2: condition could not be analysed"
    report = Report("0.1.0", "config", "input", "LOW", critical=[reason])
    monkeypatch.setattr(mcp_server.pipeline, "run", lambda *args, **kwargs: report)

    result = _call("check", path=str(tmp_path))

    assert result["content"][0]["text"].startswith("RULEDRIFT INCOMPLETE")
    assert result["structuredContent"]["verdict"] == "INCOMPLETE"
    assert result["structuredContent"]["critical"] == [reason]


def test_bad_requests_get_errors_not_a_crash():
    assert _call("check", path="/no/such/dir")["isError"] is True
    unknown = mcp_server.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "rm"}})
    assert unknown["error"]["code"] == -32602
    out = io.StringIO()
    mcp_server.serve(io.StringIO("not json\n\n" + json.dumps({"jsonrpc": "2.0", "id": 4, "method": "ping"}) + "\n"), out)
    replies = [json.loads(line) for line in out.getvalue().splitlines()]
    assert replies[0]["error"]["code"] == -32700 and replies[1] == {"jsonrpc": "2.0", "id": 4, "result": {}}


def test_cli_serves_over_stdio():
    request = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}) + "\n"
    done = subprocess.run([sys.executable, "-m", "ruledrift", "mcp"], input=request, capture_output=True,
                          text=True, timeout=60)
    assert done.returncode == 0 and json.loads(done.stdout)["result"]["tools"][0]["name"] == "check"


def test_cli_reads_utf8_requests_whatever_the_console_code_page(tmp_path):
    folder = tmp_path / "проект"
    folder.mkdir()
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": "check", "arguments": {"path": str(folder / "нет")}}}
    done = subprocess.run([sys.executable, "-m", "ruledrift", "mcp"], capture_output=True, timeout=60,
                          input=(json.dumps(request, ensure_ascii=False) + "\n").encode("utf-8"))
    text = json.loads(done.stdout.decode("utf-8"))["result"]["content"][0]["text"]
    assert "проект" in text and "нет" in text

"""`ruledrift mcp`: RuleDrift as an MCP server for AI coding agents (stdio, JSON-RPC 2.0).

No SDK: the protocol part we need is a few messages. Tools only read the project; the verdict
stays deterministic. Connect: `claude mcp add ruledrift -- ruledrift mcp`.
"""
import json
import sys
from pathlib import Path

from . import __version__, config as config_mod, pipeline
from .report.agent_report import to_agent
from .report.text_report import split, verdict

PROTOCOL = "2025-06-18"
TOOLS = [
    {
        "name": "check",
        "description": "Find copies of one business rule that no longer agree (RuleDrift). Run it after "
                       "changing code; fix every problem it lists, then run it again until verdict is PASSED. "
                       "Never add ids to the ignore list yourself.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "project folder or file, absolute or relative"},
                "base": {"type": "string", "description": "judge only problems new since this git revision, "
                                                          "e.g. HEAD or origin/main"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "explain",
        "description": "Details of one RuleDrift problem: every copy with its code, what differs, an input "
                       "where the copies disagree, and how to fix it.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "the same path given to check"},
                "id": {"type": "string", "description": "problem id from check"},
            },
            "required": ["path", "id"],
        },
    },
]


def _report(path: str, base: str | None = None):
    root = Path(path).expanduser()
    if not root.exists():
        raise ValueError(f"path does not exist: {path}")
    cfg, headlines = config_mod.for_check(root, base=base)
    return pipeline.run(root, cfg, base, headlines=headlines), cfg


def _finding(f) -> dict:
    return {
        "id": f.id, "rule": f.rule, "risk": f.risk,
        "copies": [{"file": c.loc.file, "line": c.loc.start_line, "symbol": c.symbol, "code": c.text}
                   for c in f.locations],
        "difference": list(f.difference), "fix": f.hint,
    }


def check(path: str, base: str | None = None) -> tuple[str, dict]:
    report, cfg = _report(path, base)
    judged, _ = split(report)
    state = verdict(report, cfg.fail_on)[0].split()[0]
    data = {"verdict": state, "risk": report.risk, "fail_on": cfg.fail_on,
            "problems": [_finding(f) for f in judged], "cannot_read": list(report.unreadable)}
    if report.critical:
        data["critical"] = list(report.critical)
    return to_agent(report, cfg.fail_on), data


def explain(path: str, id: str) -> tuple[str, dict]:
    report, _ = _report(path)
    found = next((f for f in report.findings if f.id.startswith(id)), None)
    if found is None:
        raise ValueError(f"no problem with id {id}; run check again, ids change when the code changes")
    data = _finding(found)
    lines = [f"[{found.rule} {found.risk}] id={found.id}"]
    lines += [f"copy {c['file']}:{c['line']} ({c['symbol']}): {c['code']}" for c in data["copies"]]
    lines += [f"difference: {d}" for d in data["difference"]]
    lines += [f"fix: {found.hint}"] if found.hint else []
    return "\n".join(lines) + "\n", data


def handle(message: dict) -> dict | None:
    """One JSON-RPC message in, the reply out (None for notifications)."""
    method, msg_id, params = message.get("method"), message.get("id"), message.get("params") or {}
    if msg_id is None:  # notifications/initialized and friends need no answer
        return None
    try:
        if method == "initialize":
            result = {"protocolVersion": params.get("protocolVersion", PROTOCOL),
                      "capabilities": {"tools": {}},
                      "serverInfo": {"name": "ruledrift", "version": __version__}}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            name, args = params.get("name"), params.get("arguments") or {}
            tool = {"check": check, "explain": explain}.get(name)
            if tool is None:
                return _error(msg_id, -32602, f"unknown tool {name}")
            try:
                text, data = tool(**args)
                result = {"content": [{"type": "text", "text": text}], "structuredContent": data, "isError": False}
            except (TypeError, ValueError, OSError) as exc:  # a tool error the agent can read and correct
                result = {"content": [{"type": "text", "text": f"error: {exc}"}], "isError": True}
        else:
            return _error(msg_id, -32601, f"method not found: {method}")
    except Exception as exc:  # never let one bad request end the session
        return _error(msg_id, -32603, str(exc))
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error(msg_id, code: int, text: str) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": text}}


def serve(stdin=None, stdout=None) -> int:
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    if hasattr(stdin, "reconfigure"):  # MCP is UTF-8; a Windows pipe would be read as the ANSI code page
        stdin.reconfigure(encoding="utf-8", errors="replace")
    if stdin.isatty():
        sys.stderr.write("ruledrift mcp: waiting for an MCP client on stdin (Ctrl+C to stop).\n"
                         "Connect it from your agent instead: claude mcp add ruledrift -- ruledrift mcp\n")
    for line in stdin:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            reply = _error(None, -32700, "parse error")
        else:
            reply = handle(message) if isinstance(message, dict) else _error(None, -32600, "invalid request")
        if reply is not None:
            stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            stdout.flush()
    return 0

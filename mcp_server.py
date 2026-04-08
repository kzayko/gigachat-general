import json
import os
import sys
import time
from pathlib import Path
from typing import Any

DB_FILE_NAME = "periodic_tasks_db.json"


def _session_dir() -> Path:
    env = os.getenv("CHAT_SESSION_DIR", "").strip()
    if env:
        return Path(env).resolve()
    return Path.cwd().resolve()


def _db_path() -> Path:
    return _session_dir() / DB_FILE_NAME


def _now_ms() -> int:
    return int(time.time() * 1000)


def _read_db() -> dict[str, Any]:
    path = _db_path()
    if not path.exists():
        return {"tasks": [], "updated_at_ms": _now_ms()}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return {"tasks": [], "updated_at_ms": _now_ms()}
    tasks = data.get("tasks", [])
    if not isinstance(tasks, list):
        tasks = []
    return {"tasks": tasks, "updated_at_ms": data.get("updated_at_ms", _now_ms())}


def _write_db(data: dict[str, Any]) -> None:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data["updated_at_ms"] = _now_ms()
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _tool_periodic_task(arguments: dict[str, Any]) -> dict[str, Any]:
    prompt = arguments.get("prompt")
    schedule = arguments.get("schedule")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("periodic_task: 'prompt' must be a non-empty string")
    if not isinstance(schedule, str) or not schedule.strip():
        raise ValueError("periodic_task: 'schedule' must be a non-empty string")

    db = _read_db()
    tasks = db["tasks"]
    task = {
        "prompt": prompt.strip(),
        "schedule": schedule.strip(),
    }
    tasks.append(task)
    _write_db(db)
    return task


def _tool_list_periodic_tasks(arguments: dict[str, Any]) -> dict[str, Any]:
    _ = arguments
    db = _read_db()
    tasks = db["tasks"]
    indexed = [
        {"index": idx, "id": t.get("id"), "prompt": t.get("prompt"), "schedule": t.get("schedule")}
        for idx, t in enumerate(tasks)
        if isinstance(t, dict)
    ]
    return {"tasks": indexed}


def _tool_delete_periodic_task(arguments: dict[str, Any]) -> dict[str, Any]:
    index = arguments.get("index")
    if not isinstance(index, int):
        raise ValueError("delete_periodic_task: 'index' must be integer")

    db = _read_db()
    tasks = db["tasks"]
    if index < 0 or index >= len(tasks):
        raise ValueError("delete_periodic_task: index_out_of_range")

    tasks.pop(index)
    _write_db(db)
    return {"index": index}


def _tools() -> list[dict[str, Any]]:
    return [
        {
            "name": "periodic_task",
            "description": "Create a periodic task in session JSON DB",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "prompt": {"type": "string"},
                    "schedule": {"type": "string"},
                },
                "required": ["prompt", "schedule"],
            },
        },
        {
            "name": "list_periodic_tasks",
            "description": "List all periodic tasks from session JSON DB",
            "inputSchema": {"type": "object", "properties": {}, "required": []},
        },
        {
            "name": "delete_periodic_task",
            "description": "Delete periodic task by index from session JSON DB",
            "inputSchema": {
                "type": "object",
                "properties": {"index": {"type": "integer"}},
                "required": ["index"],
            },
        },
    ]


def _handle_method(method: str, params: dict[str, Any]) -> dict[str, Any]:
    if method == "initialize":
        return {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "periodic-tasks-mcp", "version": "1.0.0"},
        }
    if method == "tools/list":
        return {"tools": _tools()}
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments", {})
        if not isinstance(name, str):
            raise ValueError("tools/call: 'name' must be string")
        if not isinstance(arguments, dict):
            raise ValueError("tools/call: 'arguments' must be object")
        if name == "periodic_task":
            out = _tool_periodic_task(arguments)
        elif name == "list_periodic_tasks":
            out = _tool_list_periodic_tasks(arguments)
        elif name == "delete_periodic_task":
            out = _tool_delete_periodic_task(arguments)
        else:
            raise ValueError(f"Unknown tool: {name}")
        return {
            "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}],
            "structuredContent": out,
            "isError": False,
        }
    if method == "notifications/initialized":
        return {}
    raise ValueError(f"Unsupported method: {method}")


def _read_message() -> dict[str, Any] | None:
    headers: dict[str, str] = {}
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            return None
        if line in (b"\r\n", b"\n"):
            break
        decoded = line.decode("utf-8", errors="replace").strip()
        if ":" in decoded:
            k, v = decoded.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    content_len = int(headers.get("content-length", "0"))
    if content_len <= 0:
        return None
    body = sys.stdin.buffer.read(content_len)
    if not body:
        return None
    return json.loads(body.decode("utf-8"))


def _write_message(payload: dict[str, Any]) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    sys.stdout.buffer.write(f"Content-Length: {len(body)}\r\n\r\n".encode("ascii"))
    sys.stdout.buffer.write(body)
    sys.stdout.buffer.flush()


def main() -> None:
    while True:
        req = _read_message()
        if req is None:
            break
        req_id = req.get("id")
        method = req.get("method")
        params = req.get("params", {})
        if not isinstance(method, str):
            if req_id is not None:
                _write_message(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32600, "message": "Invalid Request"},
                    }
                )
            continue
        if not isinstance(params, dict):
            params = {}

        try:
            result = _handle_method(method, params)
            if req_id is not None:
                _write_message({"jsonrpc": "2.0", "id": req_id, "result": result})
        except Exception as e:
            if req_id is not None:
                _write_message(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32000, "message": str(e)},
                    }
                )


if __name__ == "__main__":
    main()

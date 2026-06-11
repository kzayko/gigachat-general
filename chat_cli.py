import argparse
import json
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

from chat_completions_api import chat_completions_version_label, post_chat_completions
from giga_common import get_chat_completions_version

DEFAULT_SETTINGS_FILE = ".chatsettings"
CHATLOG_FILE = "chatlog.txt"
RAW_LOG_FILE = "chatlog_raw.jsonl"
MCP_LOG_FILE = "mcp_log.jsonl"
SETTINGS_SNAPSHOT = "settings.snapshot.json"
DEFAULT_MODEL = "GigaChat-2-Pro"


def _now_ms() -> int:
    return int(time.time() * 1000)


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _append_jsonl(path: Path, payload: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(payload, ensure_ascii=False))
        f.write("\n")


def _append_mcp_log(path: Path, event: str, payload: dict[str, Any]) -> None:
    _append_jsonl(
        path,
        {
            "ts_ms": _now_ms(),
            "event": event,
            **payload,
        },
    )


def _append_chatlog(
    path: Path,
    role: str,
    text: str | None = None,
    function_name: str | None = None,
    function_args: Any | None = None,
    function_state_id: str | None = None,
) -> None:
    data: dict[str, Any] = {"role": role}
    if text is not None:
        data["text"] = text
    if function_name:
        data["function"] = function_name
    if function_args is not None:
        data["parameters"] = function_args
    if function_state_id:
        data["function_state_id"] = function_state_id
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(data, ensure_ascii=False))
        f.write("\n")


def _chat_root(workdir: Path) -> Path:
    return workdir / "chat_sessions"


def _create_session_dir(workdir: Path) -> Path:
    root = _chat_root(workdir)
    root.mkdir(parents=True, exist_ok=True)
    day = datetime.now().strftime("%Y-%m-%d")
    prefix = f"{day}_"
    max_idx = 0
    for child in root.iterdir():
        if not child.is_dir() or not child.name.startswith(prefix):
            continue
        suffix = child.name[len(prefix) :]
        if suffix.isdigit():
            max_idx = max(max_idx, int(suffix))
    session_dir = root / f"{day}_{max_idx + 1:03d}"
    session_dir.mkdir(parents=True, exist_ok=False)
    return session_dir


def _resolve_continue_dir(workdir: Path, continue_dir: str) -> Path:
    path = Path(continue_dir)
    if not path.is_absolute():
        path = (workdir / path).resolve()
    if not path.exists() or not path.is_dir():
        raise FileNotFoundError(f"Session directory not found: {path}")
    return path


def _load_settings(settings_path: Path) -> dict[str, Any]:
    if not settings_path.exists():
        raise FileNotFoundError(f"Settings file not found: {settings_path}")
    return _read_json(settings_path)


def _resolve_function_paths(settings: dict[str, Any], settings_path: Path) -> list[Path]:
    raw_files = settings.get("function_files", [])
    if not isinstance(raw_files, list):
        raise ValueError("'function_files' in settings must be a list")
    result: list[Path] = []
    for item in raw_files:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("Each entry in 'function_files' must be a non-empty string")
        p = Path(item)
        if not p.is_absolute():
            p = (settings_path.parent / p).resolve()
        if not p.exists():
            raise FileNotFoundError(f"Function file not found: {p}")
        result.append(p)
    return result


def _build_payload(
    settings: dict[str, Any],
    messages: list[dict[str, Any]],
    functions: list[dict[str, Any]],
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": settings.get("model", DEFAULT_MODEL),
        "messages": messages,
    }
    preset = settings.get("preset", {})
    if not isinstance(preset, dict):
        raise ValueError("'preset' in settings must be an object")
    payload.update(preset)
    if functions:
        payload["functions"] = functions
        payload.setdefault("function_call", "auto")
    return payload


def _extract_turn_message(api_result: dict[str, Any]) -> dict[str, Any]:
    choices = api_result.get("choices")
    if not isinstance(choices, list) or not choices:
        raise RuntimeError("API response does not contain choices")
    message = choices[0].get("message")
    if not isinstance(message, dict):
        raise RuntimeError("API response does not contain message in choices[0]")
    return message


def _short_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def _load_chat_history_from_text(chatlog_path: Path) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    if not chatlog_path.exists():
        return messages
    for line in chatlog_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        entry = json.loads(line)
        role = entry.get("role")
        if role == "assistant":
            msg: dict[str, Any] = {"role": "assistant", "content": entry.get("text", "")}
            if "function_state_id" in entry:
                msg["functions_state_id"] = entry["function_state_id"]
            if entry.get("function"):
                msg["function_call"] = {
                    "name": entry["function"],
                    "arguments": entry.get("parameters", {}),
                }
            messages.append(msg)
        elif role == "function":
            function_msg: dict[str, Any] = {
                "role": "function",
                "content": entry.get("text", ""),
            }
            if entry.get("function"):
                function_msg["name"] = entry["function"]
            messages.append(function_msg)
        elif role in ("user", "system"):
            messages.append({"role": role, "content": entry.get("text", "")})
    return messages


def _prepare_session(
    workdir: Path,
    settings_file: str,
    continue_dir: str | None,
) -> tuple[Path, dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    if continue_dir:
        session_dir = _resolve_continue_dir(workdir, continue_dir)
        settings_path = session_dir / SETTINGS_SNAPSHOT
        settings = _load_settings(settings_path)
        functions = []
        for rel in settings.get("_copied_function_files", []):
            fpath = session_dir / rel
            functions.append(_read_json(fpath))
        messages = _load_chat_history_from_text(session_dir / CHATLOG_FILE)
        if not messages:
            # Fallback if compact log is empty.
            raw_file = session_dir / RAW_LOG_FILE
            if raw_file.exists():
                for line in raw_file.read_text(encoding="utf-8").splitlines():
                    if not line.strip():
                        continue
                    row = json.loads(line)
                    request = row.get("request", {})
                    req_messages = request.get("messages")
                    if isinstance(req_messages, list):
                        messages = req_messages
        return session_dir, settings, functions, messages

    settings_path = (workdir / settings_file).resolve()
    settings = _load_settings(settings_path)
    function_paths = _resolve_function_paths(settings, settings_path)
    functions = [_read_json(p) for p in function_paths]

    session_dir = _create_session_dir(workdir)
    shutil.copy2(settings_path, session_dir / Path(settings_file).name)
    copied_function_files: list[str] = []
    for p in function_paths:
        target = session_dir / p.name
        if target.exists():
            stem = p.stem
            suffix = p.suffix
            idx = 2
            while target.exists():
                target = session_dir / f"{stem}_{idx}{suffix}"
                idx += 1
        shutil.copy2(p, target)
        copied_function_files.append(target.name)

    snapshot = dict(settings)
    snapshot["_source_settings_file"] = str(settings_path)
    snapshot["_copied_function_files"] = copied_function_files
    _write_json(session_dir / SETTINGS_SNAPSHOT, snapshot)

    messages: list[dict[str, Any]] = []
    prompts = settings.get("prompts", {})
    if isinstance(prompts, dict):
        system_prompt = prompts.get("system")
        user_prompt = prompts.get("user")
        if isinstance(system_prompt, str) and system_prompt.strip():
            messages.append({"role": "system", "content": system_prompt})
            _append_chatlog(session_dir / CHATLOG_FILE, role="system", text=system_prompt)
        if isinstance(user_prompt, str) and user_prompt.strip():
            messages.append({"role": "user", "content": user_prompt})
            _append_chatlog(session_dir / CHATLOG_FILE, role="user", text=user_prompt)
    return session_dir, snapshot, functions, messages


def _send_chat(payload: dict[str, Any]) -> dict[str, Any]:
    started_ms = _now_ms()
    response_data = post_chat_completions(payload, timeout=120)
    ended_ms = _now_ms()
    return {
        "request": payload,
        "response": response_data,
        "api_version": get_chat_completions_version(),
        "started_at_ms": started_ms,
        "ended_at_ms": ended_ms,
        "duration_ms": ended_ms - started_ms,
    }


def _extract_http_error(exc: Exception) -> str:
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        resp = exc.response
        body: str
        try:
            body = json.dumps(resp.json(), ensure_ascii=False)
        except Exception:
            body = resp.text
        return f"HTTP {resp.status_code}: {body}"
    return str(exc)


class MCPStdioClient:
    def __init__(
        self,
        command: str,
        args: list[str] | None = None,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        cmd = [command] + (args or [])
        merged_env = None
        if env:
            merged_env = dict(**env)
            # keep current env vars as base for MCP process
            import os

            base_env = dict(os.environ)
            base_env.update(merged_env)
            merged_env = base_env
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
            env=merged_env,
        )
        self._id = 1

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()

    def _next_id(self) -> int:
        cur = self._id
        self._id += 1
        return cur

    def _write_msg(self, payload: dict[str, Any]) -> None:
        if not self.proc.stdin:
            raise RuntimeError("MCP stdin is not available")
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
        self.proc.stdin.write(header)
        self.proc.stdin.write(body)
        self.proc.stdin.flush()

    def _read_msg(self) -> dict[str, Any]:
        if not self.proc.stdout:
            raise RuntimeError("MCP stdout is not available")
        headers: dict[str, str] = {}
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("MCP server closed stdout")
            if line in (b"\r\n", b"\n"):
                break
            decoded = line.decode("utf-8", errors="replace").strip()
            if ":" in decoded:
                k, v = decoded.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        content_len = int(headers.get("content-length", "0"))
        if content_len <= 0:
            raise RuntimeError("MCP message has invalid Content-Length")
        body = self.proc.stdout.read(content_len)
        if not body:
            raise RuntimeError("MCP message body is empty")
        return json.loads(body.decode("utf-8"))

    def _request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        req_id = self._next_id()
        self._write_msg(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": method,
                "params": params or {},
            }
        )
        while True:
            resp = self._read_msg()
            if resp.get("id") == req_id:
                if "error" in resp:
                    raise RuntimeError(f"MCP {method} error: {resp['error']}")
                return resp.get("result", {})

    def initialize(self) -> None:
        self._request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "chat-cli", "version": "1.0.0"},
            },
        )
        self._write_msg({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def list_tools(self) -> list[dict[str, Any]]:
        result = self._request("tools/list", {})
        tools = result.get("tools", [])
        if not isinstance(tools, list):
            return []
        return [t for t in tools if isinstance(t, dict)]

    def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return self._request("tools/call", {"name": tool_name, "arguments": arguments})


def _create_mcp_client(settings: dict[str, Any], workdir: Path) -> tuple[MCPStdioClient | None, dict[str, str]]:
    mcp_cfg = settings.get("mcp")
    if not isinstance(mcp_cfg, dict) or not mcp_cfg.get("enabled"):
        return None, {}
    transport = mcp_cfg.get("transport", "stdio")
    if transport != "stdio":
        raise ValueError("Only mcp.transport='stdio' is supported right now")
    command = mcp_cfg.get("command")
    if not isinstance(command, str) or not command.strip():
        raise ValueError("mcp.command must be a non-empty string")
    args = mcp_cfg.get("args", [])
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        raise ValueError("mcp.args must be a list of strings")
    cwd_val = mcp_cfg.get("cwd")
    cwd = str(workdir)
    if isinstance(cwd_val, str) and cwd_val.strip():
        cwd_path = Path(cwd_val)
        if not cwd_path.is_absolute():
            cwd_path = (workdir / cwd_path).resolve()
        cwd = str(cwd_path)
    env_cfg = mcp_cfg.get("env", {})
    if env_cfg is None:
        env_cfg = {}
    if not isinstance(env_cfg, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in env_cfg.items()
    ):
        raise ValueError("mcp.env must be an object with string key/value pairs")
    function_map_cfg = mcp_cfg.get("function_map", {})
    if function_map_cfg is None:
        function_map_cfg = {}
    if not isinstance(function_map_cfg, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in function_map_cfg.items()
    ):
        raise ValueError("mcp.function_map must be an object {function_name: tool_name}")
    env_cfg = dict(env_cfg)
    env_cfg.setdefault("CHAT_SESSION_DIR", str(workdir))
    client = MCPStdioClient(command=command, args=args, cwd=cwd, env=env_cfg)
    client.initialize()
    return client, dict(function_map_cfg)


def _normalize_function_result_input(raw_input: str) -> tuple[str, bool]:
    text = raw_input.strip()
    if not text:
        return json.dumps({"result": ""}, ensure_ascii=False), False
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return json.dumps(parsed, ensure_ascii=False), True
        # Valid JSON, but not object -> wrap to object.
        return json.dumps({"result": parsed}, ensure_ascii=False), False
    except json.JSONDecodeError:
        # Plain text input -> wrap automatically.
        return json.dumps({"result": text}, ensure_ascii=False), False


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Simple CLI chat over GigaChat API")
    parser.add_argument(
        "--settings",
        default=DEFAULT_SETTINGS_FILE,
        help="Path to .chatsettings JSON (used for new session)",
    )
    parser.add_argument(
        "--continue-dir",
        help="Existing session directory to continue (loads snapshot + chat history)",
    )
    parser.add_argument(
        "--workdir",
        default=".",
        help="Base directory for settings and chat_sessions folder",
    )
    parser.add_argument(
        "--user-text",
        help="Optional one-shot user input to send before interactive mode",
    )
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    workdir = Path(args.workdir).resolve()
    session_dir, settings, functions, messages = _prepare_session(
        workdir=workdir,
        settings_file=args.settings,
        continue_dir=args.continue_dir,
    )
    chatlog_path = session_dir / CHATLOG_FILE
    rawlog_path = session_dir / RAW_LOG_FILE
    mcp_log_path = session_dir / MCP_LOG_FILE
    mcp_client: MCPStdioClient | None = None
    mcp_function_map: dict[str, str] = {}
    mcp_available_tools: set[str] = set()

    try:
        _append_mcp_log(mcp_log_path, "startup", {"enabled": bool(settings.get("mcp", {}).get("enabled"))})
        mcp_client, mcp_function_map = _create_mcp_client(settings, workdir)
        if mcp_client:
            tool_names = {t.get("name") for t in mcp_client.list_tools() if isinstance(t.get("name"), str)}
            mcp_available_tools = {n for n in tool_names if isinstance(n, str)}
            _append_mcp_log(
                mcp_log_path,
                "tools_list",
                {"tools": sorted(mcp_available_tools)},
            )
            declared_fn_names = {f.get("name") for f in functions if isinstance(f.get("name"), str)}
            mapped = {name: mcp_function_map.get(name, name) for name in declared_fn_names}
            available_mapped = {fn for fn, tool in mapped.items() if tool in mcp_available_tools}
            missing_mapped = {fn for fn, tool in mapped.items() if tool not in mcp_available_tools}
            _append_mcp_log(
                mcp_log_path,
                "availability_check",
                {
                    "declared_functions": sorted([f for f in declared_fn_names if isinstance(f, str)]),
                    "function_map": mcp_function_map,
                    "available_functions": sorted(available_mapped),
                    "unavailable_functions": sorted(missing_mapped),
                },
            )
            print(f"MCP connected. Tools: {sorted(mcp_available_tools)}")
            if available_mapped:
                print(f"MCP callable chat functions: {sorted(available_mapped)}")
            if missing_mapped:
                print(f"MCP unavailable chat functions: {sorted(missing_mapped)}")
    except Exception as e:
        _append_mcp_log(mcp_log_path, "startup_error", {"error": str(e)})
        print(f"MCP disabled due to startup error: {e}")
        if mcp_client:
            mcp_client.close()
        mcp_client = None
        mcp_function_map = {}
        mcp_available_tools = set()

    print(f"Session directory: {session_dir}")
    print(f"API: chat/completions {chat_completions_version_label()}")
    print("Type /exit to stop.")

    if args.user_text:
        user_input = args.user_text
    else:
        user_input = None

    waiting_function_result = False
    expected_function_name: str | None = None
    if messages:
        last = messages[-1]
        last_fc = last.get("function_call") if isinstance(last, dict) else None
        if isinstance(last_fc, dict):
            waiting_function_result = True
            fname = last_fc.get("name")
            expected_function_name = fname if isinstance(fname, str) else None

    while True:
        if user_input is None:
            try:
                if waiting_function_result:
                    fn_hint = expected_function_name or "unknown_function"
                    user_input = input(f"function[{fn_hint}] result> ").strip()
                else:
                    user_input = input("you> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
        if not user_input:
            user_input = None
            continue
        if user_input in ("/exit", "/quit"):
            break

        appended_count = 0
        prev_waiting = waiting_function_result
        prev_expected_function_name = expected_function_name

        if waiting_function_result:
            normalized_content, was_object_json = _normalize_function_result_input(user_input)
            if not was_object_json:
                print(f"auto-wrapped function result: {normalized_content}")
            function_msg: dict[str, Any] = {
                "role": "function",
                "content": normalized_content,
            }
            if expected_function_name:
                function_msg["name"] = expected_function_name
            messages.append(function_msg)
            appended_count += 1
            _append_chatlog(
                chatlog_path,
                role="function",
                text=normalized_content,
                function_name=expected_function_name,
            )
            waiting_function_result = False
            expected_function_name = None
        else:
            user_msg = {"role": "user", "content": user_input}
            messages.append(user_msg)
            appended_count += 1
            _append_chatlog(chatlog_path, role="user", text=user_input)

        while True:
            payload = _build_payload(settings=settings, messages=messages, functions=functions)

            try:
                call = _send_chat(payload)
            except Exception as exc:
                for _ in range(appended_count):
                    if messages:
                        messages.pop()
                waiting_function_result = prev_waiting
                expected_function_name = prev_expected_function_name
                print(f"Request failed: {_extract_http_error(exc)}")
                user_input = None
                break

            _append_jsonl(rawlog_path, call)

            result = call["response"]
            message = _extract_turn_message(result)
            messages.append(message)

            content = _short_text(message.get("content", ""))
            function_call = message.get("function_call")
            functions_state_id = message.get("functions_state_id")

            if isinstance(function_call, dict):
                fname = function_call.get("name")
                fargs = function_call.get("arguments", {})
                print("assistant(function_call)>")
                print(f"  name: {fname}")
                print(f"  args: {json.dumps(fargs, ensure_ascii=False)}")
                if content:
                    print(f"  text: {content}")
                _append_chatlog(
                    chatlog_path,
                    role="assistant",
                    text=content,
                    function_name=fname if isinstance(fname, str) else None,
                    function_args=fargs,
                    function_state_id=(
                        functions_state_id if isinstance(functions_state_id, str) else None
                    ),
                )

                tool_name = None
                if isinstance(fname, str):
                    tool_name = mcp_function_map.get(fname, fname)
                can_auto_call = bool(
                    mcp_client and isinstance(tool_name, str) and tool_name in mcp_available_tools
                )

                if can_auto_call:
                    call_args = fargs if isinstance(fargs, dict) else {}
                    _append_mcp_log(
                        mcp_log_path,
                        "tool_call_start",
                        {
                            "function_name": fname,
                            "tool_name": tool_name,
                            "arguments": call_args,
                        },
                    )
                    try:
                        mcp_result = mcp_client.call_tool(tool_name, call_args)  # type: ignore[arg-type]
                        _append_mcp_log(
                            mcp_log_path,
                            "tool_call_result",
                            {
                                "function_name": fname,
                                "tool_name": tool_name,
                                "result": mcp_result,
                            },
                        )
                    except Exception as exc:
                        _append_mcp_log(
                            mcp_log_path,
                            "tool_call_error",
                            {
                                "function_name": fname,
                                "tool_name": tool_name,
                                "arguments": call_args,
                                "error": str(exc),
                            },
                        )
                        print(f"MCP call failed for {tool_name}: {exc}")
                        waiting_function_result = True
                        expected_function_name = fname if isinstance(fname, str) else None
                        break

                    function_content = json.dumps(mcp_result, ensure_ascii=False)
                    print(f"function[{fname}] auto-result> {function_content}")
                    function_msg = {"role": "function", "content": function_content}
                    if isinstance(fname, str):
                        function_msg["name"] = fname
                    messages.append(function_msg)
                    _append_chatlog(
                        chatlog_path,
                        role="function",
                        text=function_content,
                        function_name=fname if isinstance(fname, str) else None,
                    )
                    waiting_function_result = False
                    expected_function_name = None
                    continue

                waiting_function_result = True
                expected_function_name = fname if isinstance(fname, str) else None
                break

            print(f"assistant> {content}")
            _append_chatlog(
                chatlog_path,
                role="assistant",
                text=content,
                function_state_id=(
                    functions_state_id if isinstance(functions_state_id, str) else None
                ),
            )
            break

        user_input = None

    print("Done.")
    if mcp_client:
        mcp_client.close()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"Fatal error: {e}", file=sys.stderr)
        sys.exit(1)

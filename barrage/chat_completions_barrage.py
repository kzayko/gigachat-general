"""
Обстрел модели через chat/completions в SSE-режиме.

Вход:
  --prompt / позиционный аргумент — пользовательский запрос
  --config — JSON (аналог DTO API): system, functions/tools, model_options, …

Выход:
  сгруппированный текст, тулы отдельными строками, статус финального чанка,
  тайминги first_byte / first_token, общее время и длина ответа.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

BARRAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = BARRAGE_DIR.parent
OUTPUT_DIR = BARRAGE_DIR / "output"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dotenv import load_dotenv

# Локальный .env этой папки имеет приоритет над корневым.
load_dotenv(BARRAGE_DIR / ".env", override=True)

import requests
from datetime import datetime, timezone

from chat_completions_api import (
    chat_completions_url,
    chat_completions_version_label,
    convert_request_v1_to_v2,
    format_curl_post,
    _curl_logging_enabled,
    _curl_log_file,
    _curl_log_to_stderr,
    _mask_headers_for_curl,
    _append_utf8_log,
)
from giga_common import auth_headers, configure_console_utf8, get_chat_completions_version

DEFAULT_CONFIG = {
    "model": "GigaChat-2-Pro",
    "system_prompt": "Ты полезный ассистент. Отвечай кратко.",
    "functions": [
        {
            "name": "weather_forecast",
            "description": "Возвращает прогноз погоды на заданный период",
            "parameters": {
                "type": "object",
                "properties": {
                    "location": {
                        "type": "string",
                        "description": "Город или регион, например Moscow",
                    },
                    "num_days": {
                        "type": "integer",
                        "description": "Количество дней прогноза",
                    },
                    "format": {
                        "type": "string",
                        "enum": ["celsius", "fahrenheit"],
                        "description": "Единицы температуры",
                    },
                },
                "required": ["location", "num_days"],
            },
        }
    ],
    "function_call": "auto",
    "temperature": 0.7,
    "max_tokens": 1024,
}


@dataclass
class StreamTimings:
    t_request_start: float
    t_first_byte: float | None = None
    t_first_token: float | None = None
    t_end: float | None = None

    def ms_first_byte(self) -> float | None:
        if self.t_first_byte is None:
            return None
        return (self.t_first_byte - self.t_request_start) * 1000

    def ms_first_token(self) -> float | None:
        if self.t_first_token is None:
            return None
        return (self.t_first_token - self.t_request_start) * 1000

    def ms_total(self) -> float | None:
        if self.t_end is None:
            return None
        return (self.t_end - self.t_request_start) * 1000


@dataclass
class StreamResult:
    timings: StreamTimings
    text: str = ""
    finish_reason: str | None = None
    usage: dict[str, Any] | None = None
    model: str | None = None
    tool_state_id: str | None = None
    function_calls: list[dict[str, Any]] = field(default_factory=list)
    tool_events: list[dict[str, Any]] = field(default_factory=list)
    raw_events: list[dict[str, Any]] = field(default_factory=list)
    sources: dict[str, dict[str, Any]] = field(default_factory=dict)
    http_status: int = 0
    error: str | None = None
    response_headers: dict[str, str] = field(default_factory=dict)
    additional_data: dict[str, Any] | None = None
    created_at: Any = None
    thread_id: str | None = None


def _load_config(path: Path | None) -> dict[str, Any]:
    if path is None:
        return dict(DEFAULT_CONFIG)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Config root must be a JSON object")
    return data


def _format_function_description(fn: dict[str, Any]) -> str:
    """Собрать текстовое описание функции + few_shot для system (платформенные тулы)."""
    name = fn.get("name") or "web_search"
    description = fn.get("description") or ""
    lines = [f"Описание функции {name}:", description.strip()]
    few_shots = fn.get("few_shot_examples")
    if isinstance(few_shots, list) and few_shots:
        lines.append("few_shot_examples (повторяй формат arguments как в примерах):")
        lines.append(json.dumps(few_shots, ensure_ascii=False, indent=2))
    return "\n\n".join(part for part in lines if part)


def _compose_system_prompt(config: dict[str, Any]) -> str | None:
    parts: list[str] = []
    system_prompt = config.get("system_prompt") or config.get("system")
    if isinstance(system_prompt, str) and system_prompt.strip():
        parts.append(system_prompt.strip())
    fn_desc = config.get("function_description") or config.get("platform_function")
    if isinstance(fn_desc, dict):
        parts.append(_format_function_description(fn_desc))
    if not parts:
        return None
    return "\n\n".join(parts)


def _build_messages(config: dict[str, Any], prompt: str) -> list[dict[str, Any]]:
    if "messages" in config and isinstance(config["messages"], list):
        messages = [dict(m) for m in config["messages"]]
        has_user = any(
            isinstance(m, dict) and m.get("role") == "user" for m in messages
        )
        if not has_user:
            messages.append({"role": "user", "content": prompt})
        elif prompt:
            # Replace last user content if prompt given explicitly.
            for i in range(len(messages) - 1, -1, -1):
                if isinstance(messages[i], dict) and messages[i].get("role") == "user":
                    messages[i] = {**messages[i], "content": prompt}
                    break
        return messages

    messages: list[dict[str, Any]] = []
    system_prompt = _compose_system_prompt(config)
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})
    return messages


def build_payload(config: dict[str, Any], prompt: str) -> dict[str, Any]:
    """Собрать payload запроса. Конфиг — почти DTO API; prompt подмешивается в messages."""
    payload: dict[str, Any] = {}

    passthrough_keys = (
        "model",
        "assistant_id",
        "memory_id",
        "model_options",
        "disable_filter",
        "filter_config",
        "flags",
        "storage",
        "ranker_options",
        "user_info",
        "tool_config",
        "tools",
        "function_registry",
        "functions",
        "function_call",
        "temperature",
        "top_p",
        "max_tokens",
        "repetition_penalty",
        "update_interval",
        "unnormalized_history",
        "top_logprobs",
        "reasoning",
        "response_format",
        "preset",
        "profanity_check",
    )
    for key in passthrough_keys:
        if key in config:
            payload[key] = config[key]

    payload["messages"] = _build_messages(config, prompt)
    payload["stream"] = True
    return payload


def _decode_sse_line(raw: bytes | str) -> str:
    """Decode SSE line as UTF-8. requests may guess latin-1 for streams without charset."""
    if isinstance(raw, str):
        # Already decoded (possibly wrong); recover if it looks like latin-1 mojibake of UTF-8.
        try:
            recovered = raw.encode("latin-1").decode("utf-8")
            if recovered != raw:
                return recovered
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
        return raw
    return raw.decode("utf-8", errors="replace")


def _iter_sse(response: requests.Response) -> Iterator[tuple[str | None, str]]:
    """Yield (event_name, data_payload) from SSE stream."""
    # Force UTF-8: without charset in Content-Type requests defaults to ISO-8859-1.
    response.encoding = "utf-8"
    event_name: str | None = None
    data_lines: list[str] = []

    for raw in response.iter_lines(decode_unicode=False):
        if raw is None or raw == b"":
            if data_lines:
                yield event_name, "\n".join(data_lines)
            event_name = None
            data_lines = []
            continue
        line = _decode_sse_line(raw)
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event_name = line[6:].strip()
            continue
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
            continue
        # Some gateways send bare JSON lines without data: prefix.
        if line.startswith("{") or line == "[DONE]":
            data_lines.append(line)

    if data_lines:
        yield event_name, "\n".join(data_lines)


def _extract_text_parts(content: Any) -> list[str]:
    if isinstance(content, str) and content:
        return [content]
    if not isinstance(content, list):
        return []
    parts: list[str] = []
    for item in content:
        if isinstance(item, dict):
            text = item.get("text")
            if isinstance(text, str) and text:
                parts.append(text)
        elif isinstance(item, str) and item:
            parts.append(item)
    return parts


def _extract_sources(content: Any) -> dict[str, dict[str, Any]]:
    """Достать inline_data.sources из content parts."""
    found: dict[str, dict[str, Any]] = {}
    if not isinstance(content, list):
        return found
    for item in content:
        if not isinstance(item, dict):
            continue
        inline = item.get("inline_data")
        if not isinstance(inline, dict):
            continue
        sources = inline.get("sources")
        if not isinstance(sources, dict):
            continue
        for key, value in sources.items():
            if isinstance(value, dict):
                found[str(key)] = value
    return found


def _merge_sources(dst: dict[str, dict[str, Any]], src: dict[str, dict[str, Any]]) -> None:
    for key, value in src.items():
        dst[key] = value


def _extract_function_calls(obj: dict[str, Any]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []

    def consider(fc: Any) -> None:
        if isinstance(fc, dict) and fc.get("name"):
            found.append(fc)

    consider(obj.get("function_call"))

    message = obj.get("message")
    if isinstance(message, dict):
        consider(message.get("function_call"))
        content = message.get("content")
        if isinstance(content, list):
            for item in content:
                if isinstance(item, dict):
                    consider(item.get("function_call"))

    messages = obj.get("messages")
    if isinstance(messages, list):
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            consider(msg.get("function_call"))
            content = msg.get("content")
            if isinstance(content, list):
                for item in content:
                    if isinstance(item, dict):
                        consider(item.get("function_call"))

    choices = obj.get("choices")
    if isinstance(choices, list):
        for choice in choices:
            if not isinstance(choice, dict):
                continue
            delta = choice.get("delta") or {}
            if isinstance(delta, dict):
                consider(delta.get("function_call"))
                # OpenAI-style tool_calls
                tool_calls = delta.get("tool_calls")
                if isinstance(tool_calls, list):
                    for tc in tool_calls:
                        if not isinstance(tc, dict):
                            continue
                        fn = tc.get("function")
                        if isinstance(fn, dict):
                            name = fn.get("name")
                            args = fn.get("arguments")
                            parsed_args: Any = args
                            if isinstance(args, str):
                                try:
                                    parsed_args = json.loads(args)
                                except json.JSONDecodeError:
                                    parsed_args = args
                            if name:
                                found.append({"name": name, "arguments": parsed_args})
            msg = choice.get("message")
            if isinstance(msg, dict):
                consider(msg.get("function_call"))

    return found


def _extract_tool_execution(obj: dict[str, Any]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    messages = obj.get("messages")
    if not isinstance(messages, list):
        return found
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("tool_execution"), dict):
                found.append(item["tool_execution"])
    return found


def _format_tool_line(kind: str, payload: dict[str, Any]) -> str:
    name = payload.get("name") or "?"
    extras = {k: v for k, v in payload.items() if k != "name"}
    if "arguments" in extras and extras["arguments"] is not None:
        args = extras.pop("arguments")
        args_s = json.dumps(args, ensure_ascii=False)
        rest = (
            (" " + json.dumps(extras, ensure_ascii=False)) if extras else ""
        )
        return f"[tool:{kind}] {name} args={args_s}{rest}"
    return f"[tool:{kind}] {name} {json.dumps(extras, ensure_ascii=False)}"


class StreamPrinter:
    """Группирует текстовые чанки; тулы печатает отдельными строками."""

    def __init__(self, *, silent: bool = False) -> None:
        self._text_buf: list[str] = []
        self._printed_any = False
        self._silent = silent

    def flush_text(self) -> None:
        if not self._text_buf:
            return
        text = "".join(self._text_buf)
        self._text_buf.clear()
        if not text or self._silent:
            return
        if self._printed_any:
            print()
        print(text, end="" if text.endswith("\n") else "\n", flush=True)
        self._printed_any = True

    def add_text(self, text: str) -> None:
        if text:
            self._text_buf.append(text)

    def tool(self, kind: str, payload: dict[str, Any]) -> None:
        self.flush_text()
        if self._silent:
            return
        print(_format_tool_line(kind, payload), flush=True)
        self._printed_any = True

    def close(self) -> None:
        self.flush_text()


def _consume_v1_chunk(
    chunk: dict[str, Any],
    printer: StreamPrinter,
    result: StreamResult,
    now: float,
) -> None:
    choices = chunk.get("choices")
    if not isinstance(choices, list) or not choices:
        return
    choice = choices[0]
    if not isinstance(choice, dict):
        return

    delta = choice.get("delta") or {}
    if isinstance(delta, dict):
        content = delta.get("content")
        if isinstance(content, str) and content:
            if result.timings.t_first_token is None:
                result.timings.t_first_token = now
            printer.add_text(content)
            result.text += content
        for fc in _extract_function_calls({"choices": [choice]}):
            printer.tool("function_call", fc)
            result.function_calls.append(fc)

        # function_in_progress style
        role = delta.get("role")
        if role == "function_in_progress":
            printer.tool(
                "in_progress",
                {"name": delta.get("functions_state_id") or "function", "content": content},
            )

    reason = choice.get("finish_reason")
    if isinstance(reason, str) and reason:
        result.finish_reason = reason

    usage = chunk.get("usage")
    if isinstance(usage, dict):
        result.usage = usage
    if isinstance(chunk.get("model"), str):
        result.model = chunk["model"]


def _remember_function_call(
    fc: dict[str, Any],
    printer: StreamPrinter,
    result: StreamResult,
) -> None:
    dump = json.dumps(fc, ensure_ascii=False, sort_keys=True)
    if any(
        json.dumps(x, ensure_ascii=False, sort_keys=True) == dump
        for x in result.function_calls
    ):
        return
    printer.tool("function_call", fc)
    result.function_calls.append(fc)


def _consume_v2_event(
    event_name: str | None,
    chunk: dict[str, Any],
    printer: StreamPrinter,
    result: StreamResult,
    now: float,
) -> None:
    name = (event_name or "").strip()

    if name in ("response.tool.in_progress", "response.tool.completed"):
        for te in _extract_tool_execution(chunk):
            kind = "completed" if "completed" in name else "in_progress"
            printer.tool(kind, te)
            result.tool_events.append({"event": name, **te})
        return

    messages = chunk.get("messages")
    if isinstance(messages, list):
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            state = msg.get("tool_state_id")
            if isinstance(state, str):
                result.tool_state_id = state
            content = msg.get("content")
            _merge_sources(result.sources, _extract_sources(content))
            for text in _extract_text_parts(content):
                if result.timings.t_first_token is None:
                    result.timings.t_first_token = now
                printer.add_text(text)
                result.text += text
            for item in content or []:
                if not isinstance(item, dict):
                    continue
                if isinstance(item.get("function_call"), dict):
                    _remember_function_call(item["function_call"], printer, result)
                if isinstance(item.get("tool_execution"), dict):
                    te = item["tool_execution"]
                    printer.tool("execution", te)
                    result.tool_events.append(te)
            fc_top = msg.get("function_call")
            if isinstance(fc_top, dict):
                _remember_function_call(fc_top, printer, result)

    for fc in _extract_function_calls(chunk):
        _remember_function_call(fc, printer, result)

    if name == "response.message.done" or chunk.get("finish_reason"):
        fr = chunk.get("finish_reason")
        if isinstance(fr, str):
            result.finish_reason = fr
        usage = chunk.get("usage")
        if isinstance(usage, dict):
            result.usage = usage
        if isinstance(chunk.get("model"), str):
            result.model = chunk["model"]
        if "created_at" in chunk:
            result.created_at = chunk.get("created_at")
        thread_id = chunk.get("thread_id")
        if isinstance(thread_id, str):
            result.thread_id = thread_id
        additional = chunk.get("additional_data")
        if isinstance(additional, dict):
            result.additional_data = additional
        for key in ("tool_state_id", "tools_state_id", "functions_state_id"):
            val = chunk.get(key)
            if isinstance(val, str):
                result.tool_state_id = val


def stream_chat_completion(
    payload: dict[str, Any],
    *,
    timeout: int = 120,
    print_live: bool = True,
) -> StreamResult:
    version = get_chat_completions_version()
    if version == 2:
        request_payload = convert_request_v1_to_v2(payload)
    else:
        request_payload = payload

    url = chat_completions_url()
    headers = auth_headers()
    headers["Accept"] = "text/event-stream"

    timings = StreamTimings(t_request_start=time.perf_counter())
    result = StreamResult(timings=timings)
    printer = StreamPrinter(silent=not print_live)

    response = requests.post(
        url,
        json=request_payload,
        headers=headers,
        verify=False,
        timeout=timeout,
        stream=True,
    )
    # Без charset в Content-Type requests берёт ISO-8859-1 → кракозябры в кириллице.
    response.encoding = "utf-8"
    result.http_status = response.status_code
    result.response_headers = _pick_response_headers(response)

    if response.status_code >= 400:
        try:
            err_body = response.text
        except Exception:
            err_body = ""
        result.error = err_body or f"HTTP {response.status_code}"
        result.timings.t_end = time.perf_counter()
        if _curl_logging_enabled():
            _log_stream_curl(url, headers, request_payload, response.status_code, result)
        return result

    try:
        for event_name, data_str in _iter_sse(response):
            now = time.perf_counter()
            if result.timings.t_first_byte is None:
                result.timings.t_first_byte = now

            if data_str.strip() == "[DONE]":
                break

            try:
                chunk = json.loads(data_str)
            except json.JSONDecodeError:
                continue
            if not isinstance(chunk, dict):
                continue

            result.raw_events.append(
                {"event": event_name, "data": chunk, "t_ms": (now - timings.t_request_start) * 1000}
            )

            if version == 2 or (event_name and event_name.startswith("response.")):
                _consume_v2_event(event_name, chunk, printer, result, now)
            else:
                _consume_v1_chunk(chunk, printer, result, now)

            if event_name == "response.message.done":
                break
    finally:
        result.timings.t_end = time.perf_counter()
        printer.close()
        response.close()

    if _curl_logging_enabled():
        _log_stream_curl(url, headers, request_payload, response.status_code, result)

    return result


def _pick_response_headers(response: requests.Response) -> dict[str, str]:
    wanted = (
        "x-request-id",
        "x-session-id",
        "x-channel-id",
        "content-type",
    )
    picked: dict[str, str] = {}
    for key, value in response.headers.items():
        if key.lower() in wanted:
            picked[key] = value
    return picked


def _log_stream_curl(
    url: str,
    headers: dict[str, str],
    request_payload: dict[str, Any],
    status_code: int,
    result: StreamResult,
) -> None:
    summary = {
        "finish_reason": result.finish_reason,
        "model": result.model,
        "usage": result.usage,
        "text_len": len(result.text),
        "function_calls": result.function_calls,
        "tool_events": result.tool_events,
        "response_headers": result.response_headers,
        "timings_ms": {
            "first_byte": result.timings.ms_first_byte(),
            "first_token": result.timings.ms_first_token(),
            "total": result.timings.ms_total(),
        },
        "error": result.error,
        "events_count": len(result.raw_events),
    }
    timestamp = datetime.now(timezone.utc).isoformat()
    block = "\n".join(
        [
            f"=== chat/completions stream {chat_completions_version_label()} {timestamp} ===",
            "# request",
            format_curl_post(url, _mask_headers_for_curl(headers), request_payload),
            f"# response HTTP {status_code}",
            json.dumps(summary, ensure_ascii=False, indent=2),
            "",
        ]
    )
    _append_utf8_log(_curl_log_file(), block)
    if _curl_log_to_stderr():
        print(block, file=sys.stderr, flush=True)


def _fmt_ms(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value:.1f} ms"


def _pretty(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)


def _collect_function_calls_from_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in events:
        data = item.get("data")
        if not isinstance(data, dict):
            continue
        for fc in _extract_function_calls(data):
            dump = json.dumps(fc, ensure_ascii=False, sort_keys=True)
            if dump in seen:
                continue
            seen.add(dump)
            found.append(fc)
    return found


def _event_brief(event_item: dict[str, Any]) -> str:
    name = event_item.get("event") or "data"
    t_ms = event_item.get("t_ms")
    t_s = f"+{_fmt_ms(t_ms)}" if isinstance(t_ms, (int, float)) else ""
    data = event_item.get("data")
    detail = ""
    if isinstance(data, dict):
        fcs = _extract_function_calls(data)
        if fcs:
            fc = fcs[0]
            args = fc.get("arguments")
            detail = f" call={fc.get('name')} args={json.dumps(args, ensure_ascii=False)}"
        else:
            tes = _extract_tool_execution(data)
            if tes:
                te = tes[0]
                detail = f" tool={te.get('name')} status={te.get('status', '…')}"
            else:
                texts = []
                for msg in data.get("messages") or []:
                    if isinstance(msg, dict):
                        texts.extend(_extract_text_parts(msg.get("content")))
                if texts:
                    joined = "".join(texts).replace("\n", " ")
                    if len(joined) > 80:
                        joined = joined[:77] + "..."
                    detail = f' text="{joined}"'
                elif data.get("finish_reason"):
                    detail = f" finish_reason={data.get('finish_reason')}"
    return f"{t_s:<14} {name}{detail}"


def build_result_dump(
    result: StreamResult,
    *,
    shot: int = 1,
    prompt: str | None = None,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    function_calls = result.function_calls or _collect_function_calls_from_events(
        result.raw_events
    )
    return {
        "shot": shot,
        "prompt": prompt,
        "request": {
            "model": (payload or {}).get("model"),
            "tools": (payload or {}).get("tools"),
            "tool_config": (payload or {}).get("tool_config"),
            "functions": (payload or {}).get("functions"),
            "function_call": (payload or {}).get("function_call"),
        },
        "http_status": result.http_status,
        "response_headers": result.response_headers,
        "model": result.model,
        "finish_reason": result.finish_reason,
        "tool_state_id": result.tool_state_id,
        "thread_id": result.thread_id,
        "created_at": result.created_at,
        "usage": result.usage,
        "additional_data": result.additional_data,
        "timings_ms": {
            "first_byte": result.timings.ms_first_byte(),
            "first_token": result.timings.ms_first_token(),
            "total": result.timings.ms_total(),
        },
        "performance": {
            "response_chars": len(result.text),
            "output_tokens": (
                (result.usage or {}).get("output_tokens")
                or (result.usage or {}).get("completion_tokens")
            ),
        },
        "function_calls": function_calls,
        "tool_events": result.tool_events,
        "sources": result.sources,
        "text": result.text,
        "error": result.error,
        "events": result.raw_events,
    }


def default_events_dump_path() -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return OUTPUT_DIR / f"events_{stamp}.json"


def save_events_dump(path: Path, dumps: list[dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dumps, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _sources_prefer_key(item: tuple[str, dict[str, Any]]) -> tuple[int, int | str]:
    key, meta = item
    url = str(meta.get("url") or "")
    preferred = 0 if "my.tretyakov.ru" in url else 1
    try:
        numeric = int(key)
    except ValueError:
        numeric = key
    return preferred, numeric


def print_sources(result: StreamResult, *, shot: int | None = None) -> None:
    prefix = f"[#{shot}] " if shot is not None else ""
    print()
    print(f"{prefix}=== SOURCES ===")
    if not result.sources:
        print("n/a")
        return
    has_main = False
    for key, meta in sorted(result.sources.items(), key=_sources_prefer_key):
        url = str(meta.get("url") or "")
        title = str(meta.get("title") or "")
        marker = ""
        if "my.tretyakov.ru" in url:
            marker = "  << MAIN"
            has_main = True
        print(f"[{key}] {title}")
        print(f"     {url}{marker}")
    if not has_main:
        print("WARN: среди sources нет my.tretyakov.ru (главный источник не найден)")


def print_metadata(result: StreamResult, *, shot: int | None = None) -> None:
    prefix = f"[#{shot}] " if shot is not None else ""
    function_calls = result.function_calls or _collect_function_calls_from_events(
        result.raw_events
    )

    print_sources(result, shot=shot)

    print()
    print(f"{prefix}=== META ===")
    print(f"http:            {result.http_status}")
    print(f"finish_reason:   {result.finish_reason or 'n/a'}")
    print(f"model:           {result.model or 'n/a'}")
    if result.created_at is not None:
        print(f"created_at:      {result.created_at}")
    if result.thread_id:
        print(f"thread_id:       {result.thread_id}")
    if result.tool_state_id:
        print(f"tool_state_id:   {result.tool_state_id}")
    if result.response_headers:
        print("headers:")
        for key, value in result.response_headers.items():
            print(f"  {key}: {value}")
    if result.error:
        print(f"error:           {result.error[:800]}")

    print(f"{prefix}=== USAGE ===")
    if result.usage:
        usage = result.usage
        details = usage.get("input_tokens_details")
        print(f"input_tokens:    {usage.get('input_tokens', 'n/a')}")
        if isinstance(details, dict):
            print(f"  prompt_tokens: {details.get('prompt_tokens', 'n/a')}")
            print(f"  cached_tokens: {details.get('cached_tokens', 'n/a')}")
        print(f"output_tokens:   {usage.get('output_tokens', usage.get('completion_tokens', 'n/a'))}")
        print(f"total_tokens:    {usage.get('total_tokens', 'n/a')}")
    else:
        print("n/a")

    print(f"{prefix}=== TOOLS ===")
    if function_calls:
        for i, fc in enumerate(function_calls, 1):
            print(f"[{i}] function_call")
            print(f"  name: {fc.get('name')}")
            args = fc.get("arguments", fc)
            # arguments may be nested; print whole object minus name if needed
            printable = {k: v for k, v in fc.items() if k != "name"} if "arguments" not in fc else fc.get("arguments")
            print(f"  arguments: {_pretty(printable)}")
    if result.tool_events:
        for i, te in enumerate(result.tool_events, 1):
            print(f"[{i}] tool_event")
            print(_pretty(te))
    if not function_calls and not result.tool_events:
        print("n/a")

    if result.additional_data:
        print(f"{prefix}=== ADDITIONAL_DATA ===")
        print(_pretty(result.additional_data))

    print(f"{prefix}=== TIMINGS ===")
    print(f"first_byte (technical): {_fmt_ms(result.timings.ms_first_byte())}")
    print(f"first_token:            {_fmt_ms(result.timings.ms_first_token())}")
    print(f"total:                  {_fmt_ms(result.timings.ms_total())}")

    print(f"{prefix}=== PERFORMANCE ===")
    chars = len(result.text)
    total_s = (result.timings.ms_total() or 0) / 1000
    print(f"response_chars: {chars}")
    if total_s > 0 and chars > 0:
        print(f"chars_per_sec:  {chars / total_s:.1f}")
    out_tokens = None
    if result.usage:
        out_tokens = result.usage.get("output_tokens") or result.usage.get("completion_tokens")
    if isinstance(out_tokens, int):
        print(f"output_tokens:  {out_tokens}")
        if total_s > 0 and out_tokens > 0:
            print(f"tokens_per_sec: {out_tokens / total_s:.2f}")

    print(f"{prefix}=== EVENTS ({len(result.raw_events)}) ===")
    if not result.raw_events:
        print("n/a")
    else:
        for i, event_item in enumerate(result.raw_events, 1):
            print(f"  #{i:<3} {_event_brief(event_item)}")


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Обстрел модели: stream chat/completions с форматированным SSE-выводом"
    )
    parser.add_argument(
        "prompt_pos",
        nargs="?",
        help="Пользовательский запрос (альтернатива --prompt)",
    )
    parser.add_argument("--prompt", "-p", help="Пользовательский запрос")
    parser.add_argument(
        "--config",
        "-c",
        type=Path,
        help="JSON-конфиг (system_prompt, functions/tools, model_options, …)",
    )
    parser.add_argument(
        "--write-example-config",
        type=Path,
        metavar="PATH",
        help="Записать пример конфига и выйти",
    )
    parser.add_argument(
        "--repeat",
        "-n",
        type=int,
        default=1,
        help="Сколько раз подряд выстрелить (обстрел)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=120,
        help="HTTP timeout секунд",
    )
    parser.add_argument(
        "--quiet-stream",
        action="store_true",
        help="Не печатать live-чанкки, только summary",
    )
    parser.add_argument(
        "--dump-events",
        nargs="?",
        const="AUTO",
        default="AUTO",
        help=(
            "Сохранить сырые SSE-события в JSON (по умолчанию включено: "
            f"{OUTPUT_DIR}/events_<timestamp>.json). Передайте путь или --no-dump-events."
        ),
    )
    parser.add_argument(
        "--no-dump-events",
        action="store_true",
        help="Не сохранять дамп SSE-событий",
    )
    return parser.parse_args()


def _resolve_dump_path(args: argparse.Namespace) -> Path | None:
    if args.no_dump_events:
        return None
    raw = args.dump_events
    if raw is None or raw == "AUTO":
        return default_events_dump_path()
    return Path(raw)


def main() -> None:
    configure_console_utf8()
    args = _parse_args()

    if args.write_example_config:
        args.write_example_config.parent.mkdir(parents=True, exist_ok=True)
        args.write_example_config.write_text(
            json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(f"Wrote example config: {args.write_example_config}")
        return

    prompt = args.prompt or args.prompt_pos
    if not prompt:
        print("Нужен пользовательский запрос: --prompt / позиционный аргумент", file=sys.stderr)
        sys.exit(2)

    config = _load_config(args.config)
    payload = build_payload(config, prompt)
    dump_path = _resolve_dump_path(args)

    print(f"API: chat/completions {chat_completions_version_label()} (stream)")
    print(f"model: {payload.get('model', 'n/a')}")
    print(f"prompt: {prompt}")
    if args.repeat > 1:
        print(f"repeat: {args.repeat}")
    if dump_path is not None:
        print(f"events_dump: {dump_path}")
    print("---")

    dumps: list[dict[str, Any]] = []
    for i in range(args.repeat):
        shot = i + 1 if args.repeat > 1 else None
        if shot is not None:
            print(f"\n######## shot {shot}/{args.repeat} ########")
        result = stream_chat_completion(
            payload,
            timeout=args.timeout,
            print_live=not args.quiet_stream,
        )
        # Подтянуть function_call / sources из сырых событий, если live не поймал.
        for fc in _collect_function_calls_from_events(result.raw_events):
            dump = json.dumps(fc, ensure_ascii=False, sort_keys=True)
            if not any(
                json.dumps(x, ensure_ascii=False, sort_keys=True) == dump
                for x in result.function_calls
            ):
                result.function_calls.append(fc)
        for event_item in result.raw_events:
            data = event_item.get("data")
            if not isinstance(data, dict):
                continue
            for msg in data.get("messages") or []:
                if isinstance(msg, dict):
                    _merge_sources(result.sources, _extract_sources(msg.get("content")))

        print_metadata(result, shot=shot)
        dumps.append(
            build_result_dump(
                result,
                shot=shot or 1,
                prompt=prompt,
                payload=payload,
            )
        )
        if result.error:
            if dump_path is not None:
                saved = save_events_dump(dump_path, dumps)
                print(f"\nEvents dump saved: {saved}")
            sys.exit(1)

    if dump_path is not None:
        saved = save_events_dump(dump_path, dumps)
        print(f"\nEvents dump saved: {saved}")


if __name__ == "__main__":
    main()

"""Call Bifrost /openai drop-in OpenAI-compatible chat completions API.

Docs: open2giga integrations — POST /openai/v1/chat/completions
"""

from __future__ import annotations

import argparse
import json
import os
import uuid
from typing import Any

import requests

from chat_completions_api import (
    DEFAULT_CURL_LOG_FILE,
    _append_utf8_log,
    _curl_logging_enabled,
    _curl_log_file,
    _curl_log_to_stderr,
    _mask_headers_for_curl,
    format_curl_post,
    format_curl_response,
)
from giga_common import auth_headers, configure_console_utf8, get_host

DEFAULT_MODEL = os.getenv("OPENAI_MODEL", "gpt-4")
DEFAULT_PROMPT = "Привет! Ответь коротко."


def get_openai_host() -> str:
    for name in ("OPEN2GIGA_HOST", "BIFROST_HOST", "OPENAI_BASE_URL"):
        value = os.getenv(name)
        if value:
            return value.rstrip("/")
    return get_host()


def get_openai_api_key() -> str | None:
    for name in ("OPEN2GIGA_API_KEY", "BIFROST_API_KEY", "OPENAI_API_KEY"):
        value = os.getenv(name)
        if value:
            return value
    return None


def openai_auth_headers() -> dict[str, str]:
    api_key = get_openai_api_key()
    if api_key:
        return {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        }
    # Fallback: same GigaChat token flow as other scripts in this repo.
    return auth_headers()


def openai_chat_completions_url() -> str:
    return f"{get_openai_host()}/openai/v1/chat/completions"


def _log_openai_curl(
    *,
    url: str,
    headers: dict[str, str],
    request_payload: dict[str, Any],
    status_code: int,
    response_payload: Any,
) -> None:
    from datetime import datetime, timezone
    import sys

    timestamp = datetime.now(timezone.utc).isoformat()
    block = "\n".join(
        [
            f"=== openai/v1/chat/completions {timestamp} ===",
            "# request",
            format_curl_post(url, _mask_headers_for_curl(headers), request_payload),
            format_curl_response(status_code, response_payload),
            "",
        ]
    )
    _append_utf8_log(_curl_log_file(), block)
    if _curl_log_to_stderr():
        print(block, file=sys.stderr, flush=True)


def create_openai_chat_completion(
    messages: list[dict[str, Any]] | None = None,
    model: str | None = None,
    *,
    temperature: float | None = None,
    top_p: float | None = None,
    max_tokens: int | None = None,
    stream: bool = False,
    tools: list[dict[str, Any]] | None = None,
    tool_choice: str | dict[str, Any] | None = None,
    response_format: dict[str, Any] | None = None,
    user: str | None = None,
    timeout: int = 120,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": model or DEFAULT_MODEL,
        "messages": messages
        or [
            {
                "role": "user",
                "content": DEFAULT_PROMPT,
            }
        ],
    }
    if temperature is not None:
        payload["temperature"] = temperature
    if top_p is not None:
        payload["top_p"] = top_p
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    if stream:
        payload["stream"] = True
    if tools is not None:
        payload["tools"] = tools
    if tool_choice is not None:
        payload["tool_choice"] = tool_choice
    if response_format is not None:
        payload["response_format"] = response_format
    if user is not None:
        payload["user"] = user

    url = openai_chat_completions_url()
    headers = openai_auth_headers()
    headers["X-Request-ID"] = str(uuid.uuid4())

    response = requests.post(
        url,
        json=payload,
        headers=headers,
        verify=False,
        timeout=timeout,
        stream=stream,
    )

    if stream:
        return _consume_stream(response, url=url, headers=headers, request_payload=payload)

    try:
        data: Any = response.json()
    except ValueError:
        data = {"_raw_text": response.text}

    if _curl_logging_enabled():
        _log_openai_curl(
            url=url,
            headers=headers,
            request_payload=payload,
            status_code=response.status_code,
            response_payload=data,
        )

    response.raise_for_status()
    if not isinstance(data, dict):
        raise RuntimeError("OpenAI API response is not a JSON object")
    return data


def _consume_stream(
    response: requests.Response,
    *,
    url: str,
    headers: dict[str, str],
    request_payload: dict[str, Any],
) -> dict[str, Any]:
    response.raise_for_status()
    chunks: list[dict[str, Any]] = []
    content_parts: list[str] = []
    finish_reason: str | None = None
    model: str | None = None
    completion_id: str | None = None

    for raw_line in response.iter_lines(decode_unicode=True):
        if not raw_line:
            continue
        line = raw_line.strip()
        if not line.startswith("data:"):
            continue
        data_str = line[5:].strip()
        if data_str == "[DONE]":
            break
        try:
            chunk = json.loads(data_str)
        except json.JSONDecodeError:
            continue
        if not isinstance(chunk, dict):
            continue
        chunks.append(chunk)
        completion_id = chunk.get("id") or completion_id
        model = chunk.get("model") or model
        choices = chunk.get("choices")
        if not isinstance(choices, list) or not choices:
            continue
        choice = choices[0]
        if not isinstance(choice, dict):
            continue
        delta = choice.get("delta") or {}
        if isinstance(delta, dict):
            part = delta.get("content")
            if isinstance(part, str) and part:
                content_parts.append(part)
                print(part, end="", flush=True)
        reason = choice.get("finish_reason")
        if isinstance(reason, str):
            finish_reason = reason

    if content_parts:
        print()

    assembled = {
        "id": completion_id,
        "object": "chat.completion",
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": "".join(content_parts),
                },
                "finish_reason": finish_reason or "stop",
            }
        ],
        "stream_chunks": chunks,
    }

    if _curl_logging_enabled():
        _log_openai_curl(
            url=url,
            headers=headers,
            request_payload=request_payload,
            status_code=response.status_code,
            response_payload=assembled,
        )
    return assembled


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Call Bifrost OpenAI drop-in API: POST /openai/v1/chat/completions"
        )
    )
    parser.add_argument("--prompt", help="Single user prompt text")
    parser.add_argument("--system", help="Optional system prompt")
    parser.add_argument("--messages-json", help="Raw JSON array for messages")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Model name (OpenAI style)")
    parser.add_argument("--temperature", type=float, help="Sampling temperature")
    parser.add_argument("--top-p", type=float, dest="top_p", help="Nucleus sampling top_p")
    parser.add_argument("--max-tokens", type=int, dest="max_tokens", help="Max tokens")
    parser.add_argument(
        "--stream",
        action="store_true",
        help="Enable SSE streaming",
    )
    parser.add_argument(
        "--response-format-json",
        action="store_true",
        help='Set response_format to {"type": "json_object"}',
    )
    parser.add_argument(
        "--tools-json",
        help="Tools array as JSON (OpenAI function calling format)",
    )
    parser.add_argument(
        "--tool-choice",
        default=None,
        help='Tool choice: "auto", "none", "required", or JSON object',
    )
    return parser.parse_args()


def _build_messages(args: argparse.Namespace) -> list[dict[str, Any]]:
    if args.messages_json:
        messages = json.loads(args.messages_json)
        if not isinstance(messages, list):
            raise ValueError("--messages-json must be a JSON array")
        return messages

    messages: list[dict[str, Any]] = []
    if args.system:
        messages.append({"role": "system", "content": args.system})
    messages.append(
        {
            "role": "user",
            "content": args.prompt or DEFAULT_PROMPT,
        }
    )
    return messages


def _parse_tool_choice(raw: str | None) -> str | dict[str, Any] | None:
    if raw is None:
        return None
    if raw in ("auto", "none", "required"):
        return raw
    return json.loads(raw)


def main() -> None:
    configure_console_utf8()
    args = _parse_args()
    messages = _build_messages(args)

    tools = json.loads(args.tools_json) if args.tools_json else None
    tool_choice = _parse_tool_choice(args.tool_choice)
    response_format = {"type": "json_object"} if args.response_format_json else None

    print(f"API: {openai_chat_completions_url()}")
    print(f"model: {args.model}")
    print(f"curl-лог: {DEFAULT_CURL_LOG_FILE.resolve()}")

    result = create_openai_chat_completion(
        messages=messages,
        model=args.model,
        temperature=args.temperature,
        top_p=args.top_p,
        max_tokens=args.max_tokens,
        stream=args.stream,
        tools=tools,
        tool_choice=tool_choice,
        response_format=response_format,
    )

    if not args.stream:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        choices = result.get("choices")
        if isinstance(choices, list) and choices:
            message = choices[0].get("message", {})
            content = message.get("content")
            if isinstance(content, str) and content:
                print("\n--- assistant ---")
                print(content)


if __name__ == "__main__":
    main()

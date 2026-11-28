import json
import os
import shlex
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

from giga_common import auth_headers, get_chat_completions_version, get_host

MODEL_OPTION_KEYS = {
    "preset",
    "temperature",
    "top_p",
    "max_tokens",
    "repetition_penalty",
    "update_interval",
    "unnormalized_history",
    "top_logprobs",
    "reasoning",
    "response_format",
}

TOP_LEVEL_V2_KEYS = {
    "model",
    "assistant_id",
    "memory_id",
    "messages",
    "model_options",
    "stream",
    "disable_filter",
    "filter_config",
    "flags",
    "storage",
    "ranker_options",
    "user_info",
    "tool_config",
    "tools",
    "function_registry",
}


def _parse_function_result_content(content: Any) -> Any:
    if isinstance(content, dict):
        return content
    if isinstance(content, str):
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            return content
    return content


def _message_content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for item in content:
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        if isinstance(text, str) and text:
            parts.append(text)
    return "".join(parts)


def _extract_function_call(message: dict[str, Any]) -> dict[str, Any] | None:
    function_call = message.get("function_call")
    if isinstance(function_call, dict):
        return function_call
    content = message.get("content")
    if not isinstance(content, list):
        return None
    for item in content:
        if isinstance(item, dict) and isinstance(item.get("function_call"), dict):
            return item["function_call"]
    return None


def convert_message_v1_to_v2(message: dict[str, Any]) -> dict[str, Any]:
    role = message.get("role")
    if not isinstance(role, str):
        raise ValueError("Message role must be a string")

    if role == "function":
        function_name = message.get("name", "")
        result = _parse_function_result_content(message.get("content", ""))
        return {
            "role": "tool",
            "content": [
                {
                    "function_result": {
                        "name": function_name,
                        "result": result,
                    }
                }
            ],
        }

    result: dict[str, Any] = {"role": role}
    state_id = message.get("functions_state_id") or message.get("tool_state_id")
    if isinstance(state_id, str):
        result["tool_state_id"] = state_id

    content = message.get("content")
    if isinstance(content, list):
        result["content"] = content
    else:
        text = content if isinstance(content, str) else ""
        if role == "system" or text:
            result["content"] = [{"text": text}]
        elif role == "assistant":
            result["content"] = []

    function_call = message.get("function_call")
    if isinstance(function_call, dict):
        result["function_call"] = function_call

    return result


def convert_message_v2_to_v1(message: dict[str, Any]) -> dict[str, Any]:
    role = message.get("role")
    if not isinstance(role, str):
        raise ValueError("Message role must be a string")

    if role == "tool":
        function_name = ""
        result_content: Any = ""
        for item in message.get("content", []):
            if not isinstance(item, dict):
                continue
            function_result = item.get("function_result")
            if not isinstance(function_result, dict):
                continue
            if isinstance(function_result.get("name"), str):
                function_name = function_result["name"]
            result_content = function_result.get("result", "")
        if isinstance(result_content, dict):
            content = json.dumps(result_content, ensure_ascii=False)
        else:
            content = str(result_content)
        result: dict[str, Any] = {"role": "function", "content": content}
        if function_name:
            result["name"] = function_name
        return result

    mapped_role = "assistant" if role == "reasoning" else role
    result = {"role": mapped_role}

    state_id = message.get("tool_state_id") or message.get("functions_state_id")
    if isinstance(state_id, str):
        result["functions_state_id"] = state_id

    result["content"] = _message_content_to_text(message.get("content", ""))
    function_call = _extract_function_call(message)
    if isinstance(function_call, dict):
        result["function_call"] = function_call

    return result


def _build_tool_config(function_call: Any) -> dict[str, Any] | None:
    if function_call is None:
        return None
    if function_call == "auto":
        return {"mode": "auto"}
    if function_call == "none":
        return {"mode": "none"}
    if isinstance(function_call, dict):
        name = function_call.get("name")
        if isinstance(name, str) and name:
            return {"mode": "forced", "function_name": name}
    raise ValueError(f"Unsupported function_call value: {function_call!r}")


def convert_request_v1_to_v2(payload: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    model_options: dict[str, Any] = {}

    for key, value in payload.items():
        if key == "messages":
            messages = value
            if not isinstance(messages, list):
                raise ValueError("'messages' must be a list")
            result["messages"] = [convert_message_v1_to_v2(msg) for msg in messages]
        elif key in TOP_LEVEL_V2_KEYS:
            result[key] = value
        elif key == "functions":
            if not isinstance(value, list):
                raise ValueError("'functions' must be a list")
            result["tools"] = [{"functions": {"specifications": value}}]
        elif key == "function_call":
            tool_config = _build_tool_config(value)
            if tool_config is not None:
                result["tool_config"] = tool_config
        elif key in MODEL_OPTION_KEYS:
            model_options[key] = value
        else:
            result[key] = value

    if "tools" in result and "tool_config" not in result:
        result["tool_config"] = {"mode": "auto"}

    if model_options:
        result["model_options"] = model_options

    return result


def _convert_usage_v2_to_v1(usage: dict[str, Any]) -> dict[str, Any]:
    input_details = usage.get("input_tokens_details", {})
    cached_tokens = 0
    prompt_tokens = usage.get("input_tokens", 0)
    if isinstance(input_details, dict):
        cached_tokens = input_details.get("cached_tokens", 0)
        prompt_tokens = input_details.get("prompt_tokens", prompt_tokens)

    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": usage.get("output_tokens", 0),
        "total_tokens": usage.get("total_tokens", 0),
        "precached_prompt_tokens": cached_tokens,
    }


def _pick_response_message_v2(messages: list[Any]) -> dict[str, Any]:
    for message in reversed(messages):
        if isinstance(message, dict) and message.get("role") in ("assistant", "reasoning"):
            return message
    if messages and isinstance(messages[-1], dict):
        return messages[-1]
    raise RuntimeError("v2 response does not contain a usable message")


def convert_response_v2_to_v1(response: dict[str, Any]) -> dict[str, Any]:
    messages = response.get("messages")
    if not isinstance(messages, list) or not messages:
        raise RuntimeError("v2 response does not contain messages")

    message = convert_message_v2_to_v1(_pick_response_message_v2(messages))
    usage = response.get("usage", {})
    v1_usage = _convert_usage_v2_to_v1(usage) if isinstance(usage, dict) else {}

    return {
        "choices": [
            {
                "message": message,
                "index": 0,
                "finish_reason": response.get("finish_reason", "stop"),
            }
        ],
        "created": response.get("created_at"),
        "model": response.get("model"),
        "object": "chat.completion",
        "usage": v1_usage,
        "thread_id": response.get("thread_id"),
    }


def chat_completions_version_label() -> str:
    return f"v{get_chat_completions_version()}"


def chat_completions_url() -> str:
    version = get_chat_completions_version()
    if version == 2:
        return f"{get_host()}/v2/chat/completions"
    return f"{get_host()}/v1/chat/completions"


from giga_common import OUTPUT_DIR

DEFAULT_CURL_LOG_FILE = OUTPUT_DIR / "log.txt"


def _curl_logging_enabled() -> bool:
    raw = os.getenv("CHAT_COMPLETIONS_CURL_LOG", "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def _curl_log_file() -> Path:
    raw = os.getenv("CHAT_COMPLETIONS_CURL_LOG_FILE", "").strip()
    if raw:
        return Path(raw)
    return DEFAULT_CURL_LOG_FILE


def _curl_log_to_stderr() -> bool:
    raw = os.getenv("CHAT_COMPLETIONS_CURL_LOG_STDERR", "").strip().lower()
    return raw in {"1", "true", "yes"}


def _append_utf8_log(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _mask_headers_for_curl(headers: dict[str, str]) -> dict[str, str]:
    masked = dict(headers)
    show_full_token = os.getenv("CHAT_COMPLETIONS_CURL_LOG_FULL_TOKEN", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }
    auth = masked.get("Authorization", "")
    if auth.startswith("Bearer ") and not show_full_token:
        masked["Authorization"] = "Bearer <token>"
    return masked


def format_curl_post(url: str, headers: dict[str, str], payload: dict[str, Any]) -> str:
    body = json.dumps(payload, ensure_ascii=False)
    lines = [f"curl -X POST {shlex.quote(url)} --insecure \\"]
    for index, (key, value) in enumerate(headers.items()):
        suffix = " \\" if index < len(headers) - 1 or body else ""
        lines.append(f"  -H {shlex.quote(f'{key}: {value}')}{suffix}")
    lines.append(f"  -d {shlex.quote(body)}")
    return "\n".join(lines)


def format_curl_response(status_code: int, payload: Any) -> str:
    if isinstance(payload, (dict, list)):
        body = json.dumps(payload, ensure_ascii=False, indent=2)
    else:
        body = str(payload)
    return f"# response HTTP {status_code}\n{body}"


def _log_chat_completions_curl(
    *,
    url: str,
    headers: dict[str, str],
    request_payload: dict[str, Any],
    status_code: int,
    response_payload: Any,
) -> None:
    timestamp = datetime.now(timezone.utc).isoformat()
    request_curl = format_curl_post(url, _mask_headers_for_curl(headers), request_payload)
    response_curl = format_curl_response(status_code, response_payload)
    block = "\n".join(
        [
            f"=== chat/completions {chat_completions_version_label()} {timestamp} ===",
            "# request",
            request_curl,
            response_curl,
            "",
        ]
    )
    _append_utf8_log(_curl_log_file(), block)
    if _curl_log_to_stderr():
        print(block, file=sys.stderr, flush=True)


def post_chat_completions(payload: dict[str, Any], *, timeout: int = 60) -> dict[str, Any]:
    version = get_chat_completions_version()
    if version == 2:
        request_payload = convert_request_v1_to_v2(payload)
    else:
        request_payload = payload

    url = chat_completions_url()
    headers = auth_headers()
    response = requests.post(
        url,
        json=request_payload,
        headers=headers,
        verify=False,
        timeout=timeout,
    )

    try:
        data: Any = response.json()
    except ValueError:
        data = {"_raw_text": response.text}

    if _curl_logging_enabled():
        _log_chat_completions_curl(
            url=url,
            headers=headers,
            request_payload=request_payload,
            status_code=response.status_code,
            response_payload=data,
        )

    response.raise_for_status()
    if version == 2:
        return convert_response_v2_to_v1(data)
    return data

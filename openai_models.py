"""List models via Bifrost OpenAI drop-in API: GET /openai/v1/models."""

from __future__ import annotations

import argparse
import json
import shlex
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

from chat_completions_api import (
    DEFAULT_CURL_LOG_FILE,
    _append_utf8_log,
    _curl_logging_enabled,
    _curl_log_file,
    _curl_log_to_stderr,
    _mask_headers_for_curl,
    format_curl_response,
)
from giga_common import OUTPUT_DIR, configure_console_utf8
from openai_chat_completions import get_openai_host, openai_auth_headers

DEFAULT_OUTPUT = str(OUTPUT_DIR / "openai_models.md")


def openai_models_url() -> str:
    return f"{get_openai_host()}/openai/v1/models"


def format_curl_get(url: str, headers: dict[str, str]) -> str:
    lines = [f"curl -X GET {shlex.quote(url)} --insecure \\"]
    items = list(headers.items())
    for index, (key, value) in enumerate(items):
        suffix = " \\" if index < len(items) - 1 else ""
        lines.append(f"  -H {shlex.quote(f'{key}: {value}')}{suffix}")
    return "\n".join(lines)


def _log_openai_models_curl(
    *,
    url: str,
    headers: dict[str, str],
    status_code: int,
    response_payload: Any,
) -> None:
    import sys

    timestamp = datetime.now(timezone.utc).isoformat()
    block = "\n".join(
        [
            f"=== openai/v1/models {timestamp} ===",
            "# request",
            format_curl_get(url, _mask_headers_for_curl(headers)),
            format_curl_response(status_code, response_payload),
            "",
        ]
    )
    _append_utf8_log(_curl_log_file(), block)
    if _curl_log_to_stderr():
        print(block, file=sys.stderr, flush=True)


def list_openai_models() -> dict[str, Any]:
    url = openai_models_url()
    headers = openai_auth_headers()
    headers["X-Request-ID"] = str(uuid.uuid4())

    response = requests.get(
        url,
        headers=headers,
        verify=False,
        timeout=30,
    )

    try:
        data: Any = response.json()
    except ValueError:
        data = {"_raw_text": response.text}

    if _curl_logging_enabled():
        _log_openai_models_curl(
            url=url,
            headers=headers,
            status_code=response.status_code,
            response_payload=data,
        )

    response.raise_for_status()
    if not isinstance(data, dict):
        raise RuntimeError("OpenAI models API response is not a JSON object")
    return data


def _format_models_markdown(data: dict[str, Any]) -> str:
    lines: list[str] = ["# OpenAI Models (`/openai/v1/models`)", ""]
    models = data.get("data")
    if not isinstance(models, list):
        lines.append("Не удалось распознать список моделей в ответе API.")
        lines.append("")
        lines.append("```json")
        lines.append(json.dumps(data, ensure_ascii=False, indent=2))
        lines.append("```")
        return "\n".join(lines) + "\n"

    for idx, item in enumerate(models, start=1):
        if not isinstance(item, dict):
            continue
        model_id = item.get("id", "unknown")
        model_object = item.get("object", "unknown")
        owned_by = item.get("owned_by", "unknown")
        lines.append(f"{idx}. `{model_id}`")
        lines.append(f"   - object: `{model_object}`")
        lines.append(f"   - owned_by: `{owned_by}`")
        created = item.get("created")
        if created is not None:
            lines.append(f"   - created: `{created}`")
    lines.append("")
    return "\n".join(lines)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Get models list from Bifrost OpenAI drop-in API"
    )
    parser.add_argument(
        "--output",
        default=DEFAULT_OUTPUT,
        help="Output markdown file path",
    )
    parser.add_argument(
        "--no-save",
        action="store_true",
        help="Do not write markdown file",
    )
    return parser.parse_args()


def main() -> None:
    configure_console_utf8()
    args = _parse_args()

    print(f"API: {openai_models_url()}")
    print(f"curl-лог: {DEFAULT_CURL_LOG_FILE.resolve()}")

    result = list_openai_models()
    print(json.dumps(result, ensure_ascii=False, indent=2))

    if not args.no_save:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(_format_models_markdown(result), encoding="utf-8")
        print(f"Saved models list to: {output_path}")


if __name__ == "__main__":
    main()

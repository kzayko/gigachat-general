import argparse
import json
import os
from pathlib import Path
from typing import Any

import requests

from giga_common import auth_headers, get_host

DEFAULT_MODEL = os.getenv("CHAT_MODEL", "GigaChat-2-Pro")
DEFAULT_PROMPT = "Какая погода в Москве на 3 дня?"
DEFAULT_FUNCTION_NAME = "weather_forecast"

# Function object in API-compatible format.
DEFAULT_FUNCTION_OBJECT = {
    "name": DEFAULT_FUNCTION_NAME,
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


def create_chat_completion_with_functions(
    prompt: str | None = None,
    model: str | None = None,
    function_object: dict[str, Any] | None = None,
    function_call: str | dict[str, str] = "auto",
) -> dict[str, Any]:
    payload = {
        "model": model or DEFAULT_MODEL,
        "messages": [
            {
                "role": "user",
                "content": prompt or DEFAULT_PROMPT,
            }
        ],
        "functions": [function_object or DEFAULT_FUNCTION_OBJECT],
        "function_call": function_call,
    }

    response = requests.post(
        f"{get_host()}/v1/chat/completions",
        json=payload,
        headers=auth_headers(),
        verify=False,
        timeout=60,
    )
    response.raise_for_status()
    return response.json()


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Call GigaChat chat/completions API with function calling"
    )
    parser.add_argument("--prompt", default=DEFAULT_PROMPT, help="User prompt text")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Model name")
    parser.add_argument(
        "--function-json",
        help="Function object as JSON. If not set, built-in weather function is used.",
    )
    parser.add_argument(
        "--function-json-file",
        help="Path to JSON file with function object (priority over --function-json).",
    )
    parser.add_argument(
        "--function-call",
        default="auto",
        help='Function mode: "auto", "none", or function name for forced call',
    )
    return parser.parse_args()


def main() -> None:
    args = _parse_args()

    if args.function_json_file:
        function_object = json.loads(
            Path(args.function_json_file).read_text(encoding="utf-8")
        )
    elif args.function_json:
        function_object = json.loads(args.function_json)
    else:
        function_object = DEFAULT_FUNCTION_OBJECT

    if args.function_call in ("auto", "none"):
        function_call: str | dict[str, str] = args.function_call
    else:
        function_call = {"name": args.function_call}

    result = create_chat_completion_with_functions(
        prompt=args.prompt,
        model=args.model,
        function_object=function_object,
        function_call=function_call,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

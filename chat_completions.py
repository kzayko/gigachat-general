import argparse
import json
import os
from typing import Any

import requests

from giga_common import auth_headers, get_host

DEFAULT_MODEL = os.getenv("CHAT_MODEL", "GigaChat-3-Ultra-no-fallback")
DEFAULT_PROMPT = "Привет! Ответь коротко."


def create_chat_completion(
    messages: list[dict[str, str]] | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    payload = {
        "model": model or DEFAULT_MODEL,
        "messages": messages
        or [
            {
                "role": "user",
                "content": DEFAULT_PROMPT,
            }
        ],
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
    parser = argparse.ArgumentParser(description="Call GigaChat chat/completions API")
    parser.add_argument("--prompt", help="Single user prompt text")
    parser.add_argument("--messages-json", help="Raw JSON array for messages")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Model name")
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    messages = None

    if args.messages_json:
        messages = json.loads(args.messages_json)
    elif args.prompt:
        messages = [{"role": "user", "content": args.prompt}]

    result = create_chat_completion(messages=messages, model=args.model)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

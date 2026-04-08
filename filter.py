import argparse
import json
import os
from typing import Any

import requests
from giga_common import auth_headers, get_host

DEFAULT_MODEL = os.getenv("FILTER_MODEL", "Gigafilter")
DEFAULT_INPUT = "{test}"


def filter_check(input_data: str, model: str | None = None) -> dict[str, Any]:
    payload = {
        "model": model or DEFAULT_MODEL,
        "messages": [{"role": "user", "content": input_data}],
    }
    response = requests.post(
        f"{get_host()}/v1/filter/check",
        json=payload,
        headers=auth_headers(),
        verify=False,
        timeout=30,
    )
    response.raise_for_status()
    return response.json()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Call GigaChat filter/check API")
    parser.add_argument("--input", default=DEFAULT_INPUT, help="Input text for filter")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Model name")
    args = parser.parse_args()

    result = filter_check(input_data=args.input, model=args.model)
    print(json.dumps(result, ensure_ascii=False, indent=2))
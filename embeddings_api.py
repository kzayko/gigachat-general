import argparse
import json
import os
from typing import Any

import requests

from giga_common import auth_headers, get_host

DEFAULT_MODEL = os.getenv("EMBEDDINGS_MODEL", "EmbeddingsGigaR")
DEFAULT_INPUT = "Пример текста для эмбеддинга"


def create_embeddings(
    input_data: str | list[str] | None = None,
    model: str | None = None,
) -> dict[str, Any]:
    payload = {
        "model": model or DEFAULT_MODEL,
        "input": input_data if input_data is not None else DEFAULT_INPUT,
    }
    response = requests.post(
        f"{get_host()}/v1/embeddings",
        json=payload,
        headers=auth_headers(),
        verify=False,
        timeout=60,
    )
    response.raise_for_status()
    return response.json()


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Call GigaChat embeddings API")
    parser.add_argument(
        "--input",
        action="append",
        dest="inputs",
        help="Input text. Use multiple --input for array input.",
    )
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Model name")
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    if not args.inputs:
        input_data: str | list[str] = DEFAULT_INPUT
    elif len(args.inputs) == 1:
        input_data = args.inputs[0]
    else:
        input_data = args.inputs

    result = create_embeddings(input_data=input_data, model=args.model)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

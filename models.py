import argparse
import json
import os
from pathlib import Path
from typing import Any

import requests

from giga_common import OUTPUT_DIR, auth_headers, get_host

DEFAULT_OUTPUT = str(OUTPUT_DIR / "models.md")


def list_models() -> dict[str, Any]:
    response = requests.get(
        f"{get_host()}/v1/models",
        headers=auth_headers(),
        verify=False,
        timeout=30,
    )
    response.raise_for_status()
    return response.json()


def _format_models_markdown(data: dict[str, Any]) -> str:
    lines: list[str] = ["# Models", ""]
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
    lines.append("")
    return "\n".join(lines)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Get GigaChat models list")
    parser.add_argument(
        "--output",
        default=DEFAULT_OUTPUT,
        help="Output markdown file path",
    )
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    result = list_models()
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(_format_models_markdown(result), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print(f"Saved models list to: {args.output}")


if __name__ == "__main__":
    main()

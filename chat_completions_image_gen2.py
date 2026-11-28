import argparse
import json
import os
from pathlib import Path
from typing import Any

from chat_completions_api import chat_completions_version_label, post_chat_completions
from giga_common import INPUT_DIR, configure_console_utf8

DEFAULT_MODEL = os.getenv("CHAT_MODEL", "GigaChat-2-Pro")
DEFAULT_PROMPT = "Нарисуй розового кота на фоне заката"
DEFAULT_FUNCTION_JSON = INPUT_DIR / "image_gen2.json"
IMAGE_GEN2_FAIL_REASON = "Вы используете giga.chat в прелогине. Для использования рисования войди по Сбер ID"


def image_gen2(arguments: dict[str, Any]) -> dict[str, Any]:
    """Заглушка генерации изображения по аргументам от модели."""
    return {
        "status": "fail",
        "reason": IMAGE_GEN2_FAIL_REASON,
    }


def load_function_object(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8").strip()
    if text.endswith(","):
        text = text[:-1].rstrip()
    return json.loads(text)


def get_function_name(function_object: dict[str, Any]) -> str:
    name = function_object.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Function object must contain non-empty 'name'")
    return name.strip()


def create_chat_completion(
    messages: list[dict[str, Any]],
    model: str,
    function_object: dict[str, Any],
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "functions": [function_object],
        "function_call": "auto",
    }
    return post_chat_completions(payload, timeout=60)


def extract_assistant_message(result: dict[str, Any]) -> dict[str, Any]:
    choices = result.get("choices")
    if not isinstance(choices, list) or not choices:
        raise RuntimeError("API response does not contain choices")
    message = choices[0].get("message")
    if not isinstance(message, dict):
        raise RuntimeError("API response does not contain message")
    return message


def run_function_calling_roundtrip(
    prompt: str,
    model: str,
    function_object: dict[str, Any],
) -> dict[str, Any]:
    function_name = get_function_name(function_object)
    messages: list[dict[str, Any]] = [{"role": "user", "content": prompt}]

    first_result = create_chat_completion(messages, model, function_object)
    assistant_msg = extract_assistant_message(first_result)
    messages.append(assistant_msg)

    function_call = assistant_msg.get("function_call")
    if not isinstance(function_call, dict):
        return {
            "step": "first_only",
            "first_response": first_result,
            "function_name": function_name,
            "messages": messages,
        }

    called_name = function_call.get("name")
    if called_name != function_name:
        return {
            "step": "unexpected_function",
            "first_response": first_result,
            "function_name": function_name,
            "called_function_name": called_name,
            "messages": messages,
        }

    arguments = function_call.get("arguments", {})
    if isinstance(arguments, str):
        arguments = json.loads(arguments)
    if not isinstance(arguments, dict):
        arguments = {}

    stub_result = image_gen2(arguments)

    function_msg: dict[str, Any] = {
        "role": "function",
        "name": function_name,
        "content": json.dumps(stub_result, ensure_ascii=False),
    }
    messages.append(function_msg)

    second_result = create_chat_completion(messages, model, function_object)
    final_message = extract_assistant_message(second_result)

    return {
        "step": "complete",
        "first_response": first_result,
        "function_name": function_name,
        "function_arguments": arguments,
        "function_result": stub_result,
        "final_response": second_result,
        "final_message": final_message,
        "messages": messages,
    }


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Call GigaChat with image_gen2 function: "
            "load schema from JSON, execute stub, return result to model"
        )
    )
    parser.add_argument("--prompt", default=DEFAULT_PROMPT, help="User prompt text")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Model name")
    parser.add_argument(
        "--function-json-file",
        default=str(DEFAULT_FUNCTION_JSON),
        help="Path to JSON file with image_gen2 function description",
    )
    parser.add_argument(
        "--raw",
        action="store_true",
        help="Print full JSON responses instead of a short summary",
    )
    return parser.parse_args()


def main() -> None:
    configure_console_utf8()
    args = _parse_args()
    function_object = load_function_object(Path(args.function_json_file))

    result = run_function_calling_roundtrip(
        prompt=args.prompt,
        model=args.model,
        function_object=function_object,
    )

    print(f"API: chat/completions {chat_completions_version_label()}")

    if args.raw:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return

    print("=== Шаг 1: запрос модели ===")
    expected_name = get_function_name(function_object)
    print(f"function from json: {expected_name}")
    first_msg = extract_assistant_message(result["first_response"])
    function_call = first_msg.get("function_call")
    if isinstance(function_call, dict):
        called_name = function_call.get("name")
        print(f"function_call.name: {called_name}")
        if called_name != expected_name:
            print(
                f"Ожидалась функция из json ({expected_name}), "
                f"модель вызвала: {called_name}"
            )
            return
        print(
            "function_call.arguments:",
            json.dumps(function_call.get("arguments", {}), ensure_ascii=False, indent=2),
        )
    else:
        print("Модель не вызвала функцию.")
        print(json.dumps(result["first_response"], ensure_ascii=False, indent=2))
        return

    if result.get("step") != "complete":
        print(f"Сценарий остановлен на шаге: {result.get('step')}")
        return

    print("\n=== Шаг 2: результат заглушки image_gen2 ===")
    print(json.dumps(result["function_result"], ensure_ascii=False, indent=2))

    print("\n=== Шаг 3: ответ модели после передачи результата ===")
    final_message = result["final_message"]
    print(f"content: {final_message.get('content', '')}")
    print(
        json.dumps(result["final_response"], ensure_ascii=False, indent=2),
    )


if __name__ == "__main__":
    main()

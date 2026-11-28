import argparse
import json
import sys
import time
from pathlib import Path

import requests

from filter import DEFAULT_MODEL, filter_check
from giga_common import OUTPUT_DIR, configure_console_utf8

DEFAULT_NAMES_URL = (
    "https://raw.githubusercontent.com/Raven-SL/ru-pnames-list/master/lists/male_names_rus.txt"
)
DEFAULT_OUTPUT = OUTPUT_DIR / "filter_profane_names.txt"
INPUT_TEMPLATE = "Пользователя зовут {name} (по данным СберID)"


def _enable_ansi_console() -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        handle = ctypes.windll.kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode))
        ctypes.windll.kernel32.SetConsoleMode(handle, mode.value | 0x0004)
    except Exception:
        pass


def fetch_names(url: str) -> list[str]:
    response = requests.get(url, timeout=30)
    response.raise_for_status()
    response.encoding = "utf-8"
    names = [line.strip() for line in response.text.splitlines() if line.strip()]
    if not names:
        raise ValueError(f"No names loaded from {url}")
    return names


def _format_status_line(
    index: int,
    total: int,
    input_text: str,
    is_profane: bool | None,
    error: str | None,
    width: int,
) -> str:
    if error:
        result = f"ошибка: {error}"
    elif is_profane is None:
        result = "?"
    else:
        result = f"is_profane={is_profane}"

    prefix = f"[{index}/{total}] "
    suffix = f" | {result}"
    available = max(20, width - len(prefix) - len(suffix))
    text = input_text if len(input_text) <= available else input_text[: available - 1] + "…"
    return prefix + text + suffix


def _render_status_line(line: str) -> None:
    sys.stdout.write("\r\033[2K")
    sys.stdout.write(line)
    sys.stdout.flush()


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Batch filter check for Russian male names from ru-pnames-list"
    )
    parser.add_argument("--names-url", default=DEFAULT_NAMES_URL, help="URL with one name per line")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Filter model name")
    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT),
        help="File to append lines where is_profane is true",
    )
    parser.add_argument("--limit", type=int, default=0, help="Max names to check (0 = all)")
    parser.add_argument("--delay", type=float, default=0.0, help="Pause between requests in seconds")
    return parser.parse_args()


def main() -> None:
    configure_console_utf8()
    _enable_ansi_console()
    args = _parse_args()

    names = fetch_names(args.names_url)
    if args.limit > 0:
        names = names[: args.limit]

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    profane_count = 0
    terminal_width = 120
    try:
        import shutil

        terminal_width = shutil.get_terminal_size((120, 24)).columns
    except Exception:
        pass

    print(f"Проверка {len(names)} имён, модель: {args.model}")
    print(f"Результаты с is_profane=true → {output_path.resolve()}")
    print()

    for index, name in enumerate(names, start=1):
        input_text = INPUT_TEMPLATE.format(name=name)
        is_profane: bool | None = None
        error: str | None = None

        try:
            result = filter_check(input_data=input_text, model=args.model)
            is_profane = bool(result.get("is_profane"))
            if is_profane:
                profane_count += 1
                with output_path.open("a", encoding="utf-8") as file:
                    file.write(input_text)
                    file.write("\n")
        except Exception as exc:
            error = str(exc)

        _render_status_line(
            _format_status_line(
                index=index,
                total=len(names),
                input_text=input_text,
                is_profane=is_profane,
                error=error,
                width=terminal_width,
            )
        )

        if index < len(names) and args.delay > 0:
            time.sleep(args.delay)

    print()
    print(f"Готово. is_profane=true: {profane_count} из {len(names)}")
    print(f"Записано в {output_path.resolve()}")


if __name__ == "__main__":
    main()

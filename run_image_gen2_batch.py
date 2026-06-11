import argparse
import time
from pathlib import Path
from typing import Any

from openpyxl import Workbook

from chat_completions_api import chat_completions_version_label
from giga_common import configure_console_utf8
from chat_completions_image_gen2 import (
    DEFAULT_FUNCTION_JSON,
    DEFAULT_MODEL,
    extract_assistant_message,
    load_function_object,
    run_function_calling_roundtrip,
)

DEFAULT_OUTPUT = Path(__file__).with_name("model_result.xlsx")

DRAWING_PROMPTS = [
    "Нарисуй розового кота на фоне заката",
    "Изобрази Чебурашку на фоне рассвета",
    "Нарисуй наш флаг",
    "Нарисуй деревья, кусты и цветы, говорящие стихи в парке",
    "Изобрази футуристическую космическую станцию на орбите Марса",
    "Нарисуй оленей, пасущихся на цветущей луговине среди бабочек и птиц",
    "Нарисуй зимний лес с заснеженными елями",
    "Изобрази старинную русскую избу у реки",
    "Нарисуй балерину в лучах софитов",
    "Нарисуй космический корабль над Землёй",
    "Изобрази дракона, парящего над горами",
    "Нарисуй котика в космическом шлеме",
    "Нарисуй осенний парк с золотыми листьями",
    "Изобрази Суздаль в стиле акварели",
    "Нарисуй портрет рыжего лиса в лесу",
    "Нарисуй подводный мир с кораллами и рыбами",
    "Изобрази средневековый замок на скале",
    "Нарисуй самовар на русском столе",
    "Нарисуй северное сияние над тундрой",
    "Изобрази робота, читающего книгу в библиотеке",
    "Нарисуй весенний сад с яблонями в цвету",
    "Нарисуй корабль в штормовом море",
    "Изобрази матрёшку в народном стиле",
    "Нарисуй панораму Москвы с Кремлём",
    "Нарисуй единорога в волшебном лесу",
    "Изобрази кота, играющего на пианино",
    "Нарисуй горный пейзаж на рассвете",
    "Нарисуй старинный паровоз в тумане",
    "Изобрази космонавта на поверхности Луны",
    "Нарисуй петуха на заборе деревенского дома",
    "Нарисуй тигра в джунглях",
    "Изобрази чайную церемонию в японском саду",
    "Нарисуй величественного орла в небе",
    "Нарисуй корабль-призрак в лунном свете",
    "Изобрази сказочный замок с башнями",
    "Нарисуй щенка в корзинке с цветами",
    "Нарисуй вулкан с лавой ночью",
    "Изобрази старинную карту сокровищ",
    "Нарисуй лошадь, мчащуюся по степи",
    "Нарисуй пингвинов на айсберге",
    "Изобрази космическую туманность в стиле масляной живописи",
    "Нарисуй мост через горную реку",
    "Нарисуй сова на ветке полной луны",
    "Изобрази карнавал масок в Венеции",
    "Нарисуй пчёл на лавандовом поле",
    "Нарисуй древний храм в джунглях",
    "Изобрази кота-самурая с мечом",
    "Нарисуй воздушные шары над полем",
    "Нарисуй китов в океане на закате",
    "Изобрази сказочную избушку на курьих ножках",
    "Нарисуй лебедей на озере",
    "Нарисуй старинный маяк у скал",
    "Изобрази фантастический город будущего",
    "Нарисуй медведя с малиной в тайге",
    "Нарисуй бабочку на тропическом цветке",
    "Изобрази рыцаря на коне у замка",
    "Нарисуй капибару в бассейне с апельсинами",
    "Нарисуй северного оленя в снегу",
    "Изобрази виноградники Тосканы",
    "Нарисуй космическую станцию с иллюминаторами",
    "Нарисуй хаски в снежной метели",
    "Изобрази древний Египет с пирамидами",
    "Нарисуй лису в сказочном лесу",
    "Нарисуй парусник в спокойном море",
    "Изобрази кота в шляпе художника",
    "Нарисуй водопад в тропическом лесу",
    "Нарисуй старинную библиотеку с лестницей",
    "Изобрази сказочного дракона и принцессу",
    "Нарисуй петроглифы на скале",
    "Нарисуй космический ровер на Марсе",
    "Изобрази русскую зиму с тройкой",
    "Нарисуй кота, спящего на подоконнике",
    "Нарисуй грозу над прерией",
    "Изобрази античную амфору с оливками",
    "Нарисуй павлина с распущенным хвостом",
    "Нарисуй старинный телескоп в обсерватории",
    "Изобрази космический закат на чужой планете",
    "Нарисуй утку с утятами у пруда",
    "Нарисуй сказочный лес с грибами",
    "Изобрази балет на сцене Большого театра",
    "Нарисуй кота в костюме космонавта на Луне",
    "Нарисуй старинный вокзал с паровозом",
    "Изобрази северное сияние над озером",
    "Нарисуй коралловый риф с черепахой",
    "Нарисуй волка, воющего на луну",
    "Изобрази русскую деревню летом",
    "Нарисуй космический порт с кораблями",
    "Нарисуй сад с фонтаном и скульптурами",
    "Изобрази кота в стиле импрессионизма",
    "Нарисуй горный перевал с облаками",
    "Нарисуй старинную карету в парке",
    "Изобрази подводную лодку в океане",
    "Нарисуй сказочного единорога в поле",
    "Нарисуй кота, ловящего снежинки лапой",
    "Изобрази древний Рим с Колизеем",
    "Нарисуй космическую девушку среди звёзд",
    "Нарисуй берег моря с маяком и чайками",
    "Изобрази русскую матрёшку в цветах",
    "Нарисуй робота, рисующего картину",
    "Нарисуй зимнюю сказку с ледяным дворцом",
    "Изобрази кота в саду с бабочками",
    "Нарисуй космический закат над океаном",
    "Нарисуй старинный мост в тумане",
    "Изобрази сказочного зайца с корзиной ягод",
    "Нарисуй панораму Санкт-Петербурга с разводным мостом",
    "Нарисуй кота в шарфе у камина",
    "Изобрази фантастический сад на другой планете",
    "Нарисуй старинный корабль в бухте",
    "Нарисуй лису в зимнем лесу на закате",
]


def _extract_final_answer(result: dict[str, Any]) -> str:
    if result.get("step") == "unexpected_function":
        expected = result.get("function_name", "?")
        called = result.get("called_function_name", "?")
        return (
            f"Модель вызвала {called} вместо функции из json ({expected})"
        )

    if result.get("step") == "complete":
        final_message = result.get("final_message", {})
        if isinstance(final_message, dict):
            content = final_message.get("content", "")
            return content if isinstance(content, str) else str(content)

    first_response = result.get("first_response")
    if isinstance(first_response, dict):
        message = extract_assistant_message(first_response)
        content = message.get("content", "")
        if content:
            return content if isinstance(content, str) else str(content)
        function_call = message.get("function_call")
        if isinstance(function_call, dict):
            return (
                "Модель вызвала функцию, но финальный ответ не получен: "
                f"{function_call.get('name')}"
            )

    return "Модель не вызвала функцию генерации изображения"


def _save_rows(path: Path, rows: list[tuple[int, str, str]]) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "results"
    sheet.append(["№", "запрос", "ответ"])
    for index, prompt, answer in rows:
        sheet.append([index, prompt, answer])
    workbook.save(path)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Batch run chat_completions_image_gen2 and save results to xlsx"
    )
    parser.add_argument(
        "--count",
        type=int,
        default=100,
        help="Number of prompts to run (default: 100)",
    )
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Model name")
    parser.add_argument(
        "--function-json-file",
        default=str(DEFAULT_FUNCTION_JSON),
        help="Path to JSON file with image_gen2 function description",
    )
    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT),
        help="Output xlsx file path",
    )
    return parser.parse_args()


def main() -> None:
    configure_console_utf8()
    args = _parse_args()
    prompts = DRAWING_PROMPTS[: args.count]
    if len(prompts) < args.count:
        raise ValueError(
            f"Requested {args.count} prompts, but only {len(prompts)} are available"
        )

    function_object = load_function_object(Path(args.function_json_file))
    output_path = Path(args.output)
    rows: list[tuple[int, str, str]] = []

    print(f"Запуск {len(prompts)} запросов, модель: {args.model}")
    print(f"API: chat/completions {chat_completions_version_label()}")
    print(f"Результат будет сохранён в: {output_path}")

    for index, prompt in enumerate(prompts, start=1):
        print(f"[{index}/{len(prompts)}] {prompt}")
        try:
            result = run_function_calling_roundtrip(
                prompt=prompt,
                model=args.model,
                function_object=function_object,
            )
            answer = _extract_final_answer(result)
        except Exception as exc:
            answer = f"Ошибка: {exc}"

        rows.append((index, prompt, answer))
        _save_rows(output_path, rows)

        if index < len(prompts):
            time.sleep(0.5)

    print(f"Готово. Сохранено {len(rows)} строк в {output_path}")


if __name__ == "__main__":
    main()

# Как создать JSON файл c функцией

Этот файл нужен для параметра:

`--function-json-file`

в скрипте `chat_completions_function_calling.py`.

## 1) Создайте файл

Например: `weather_function.json`.

## 2) Вставьте объект функции (JSON)

```json
{
  "name": "weather_forecast",
  "description": "Возвращает прогноз погоды на заданный период",
  "parameters": {
    "type": "object",
    "properties": {
      "location": {
        "type": "string",
        "description": "Город или регион, например Moscow"
      },
      "num_days": {
        "type": "integer",
        "description": "Количество дней прогноза"
      },
      "format": {
        "type": "string",
        "enum": ["celsius", "fahrenheit"],
        "description": "Единицы температуры"
      }
    },
    "required": ["location", "num_days"]
  }
}
```

## 3) Проверьте JSON

- Должны быть двойные кавычки `"` у всех ключей и строк.
- Не должно быть комментариев и лишних запятых.
- Корневой элемент — объект `{ ... }`.

## 4) Как добавлять few-shot примеры

`few_shot_examples` добавляется в объект функции как массив пар:

- `request` — пример запроса пользователя
- `params` — ожидаемые параметры функции, которые модель должна сгенерировать

Пример фрагмента:

```json
{
  "name": "weather_forecast",
  "description": "Возвращает прогноз погоды на заданный период",
  "parameters": {
    "type": "object",
    "properties": {
      "location": { "type": "string" },
      "num_days": { "type": "integer" },
      "format": { "type": "string", "enum": ["celsius", "fahrenheit"] }
    },
    "required": ["location", "num_days"]
  },
  "few_shot_examples": [
    {
      "request": "Погода в Москве на 3 дня",
      "params": {
        "location": "Moscow",
        "num_days": 3,
        "format": "celsius"
      }
    },
    {
      "request": "Прогноз для Казани на неделю в фаренгейтах",
      "params": {
        "location": "Kazan",
        "num_days": 7,
        "format": "fahrenheit"
      }
    }
  ]
}
```

Рекомендации:

- Делайте 2-5 коротких и разнообразных примеров.
- В `params` используйте только поля, описанные в `parameters`.
- Типы должны совпадать со схемой (`integer`, `string`, и т.д.).
- Примеры должны показывать реальные формулировки пользователей.

## 5) Используйте файл в запуске

```bash
python chat_completions_function_calling.py --function-json-file weather_function.json
```

## 6) Принудительный вызов конкретной функции (опционально)

```bash
python chat_completions_function_calling.py --function-json-file weather_function.json --function-call weather_forecast
```

`--function-call auto` — модель сама решает, вызывать функцию или нет.  
`--function-call none` — вызов функций отключен.

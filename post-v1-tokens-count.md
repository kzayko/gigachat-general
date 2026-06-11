# POST v1/tokens/count

Запрос в модель на подсчет токенов.

**Заголовки запроса:**

| Наименование | Описание | Формат | Обязательный | Пример |
| --- | --- | --- | --- | --- |
| Authorization | Информация об авторизации с помощью JWE | Bearer <JWE токен> | Нет | Bearer eyJhbGciOi.cCI6IkpXVCJ9.eyJzd.1hcnRzcG.KUkw |
| Content-Type | Формат тела ответа сервиса | application/json | Да | application/json |
| X-Request-ID | Уникальный ID запроса. По нему можно найти логи этого запроса в goprodigy и core. Если явно не прописан, то сервер сам присвоит X-Request-ID | ascii строка, 36 символов | Нет | 22345200-abe8-4f60-90c8-0d43c5f6c0f6 |
| X-Session-ID | Уникальный ID сессии. По нему можно найти логи этого запроса в goprodigy и core | ascii строка, 36 символов | Нет | 22345200-abe8-4f60-90c8-0d43c5f6c0f6 |
| X-Client-ID | Уникальный идентификатор конечного пользователя | ascii строка, 36 символов | Нет | 22345200-abe8-4f60-90c8-0d43c5f6c0f6 |

**Параметры запроса:**

|   Наименование   |   Описание   |   Формат   |   Обязательный   |   Значение по умолчанию   |   Пример   |
| --- | --- | --- | --- | --- | --- |
|   model   |   Указывает модель, которую вы хотите использовать для подсчета токенов.   |   string   |   Да   |   -   |   "GigaChat"    |
| input | Текст, для которого вы хотите получить подсчет. Может быть записан в виде строки или массива строк/токенов. | string/array of string | Да | - |   1.  "Почему не стоит выходить из комнаты? 2.  ["Почему не стоит выходить из комнаты?", "В чем заключается ошибка?"]   |

```bash
curl --location '{{baseUrl}}/tokens/count' \
--header 'Content-Type: application/json' \
--header 'Authorization: Bearer <token>' \
--data '{
  "model": "GigaChat",
  "input": "Почему не стоит выходить из комнаты?"
}
'
```

```bash
{
    "object": "tokens",
    "tokens": 7,
    "characters": 35
}
```

```bash
curl --location '{{baseUrl}}/tokens/count' \
--header 'Content-Type: application/json' \
--header 'Authorization: Bearer <token>' \
--data '{
  "model": "GigaChat",
  "input": ["Почему не стоит выходить из комнаты?", "В чем заключается ошибка?"]
}
'
```

```bash
[
    {
        "object": "tokens",
        "tokens": 7,
        "characters": 35
    },
    {
        "object": "tokens",
        "tokens": 6,
        "characters": 25
    }
]
```
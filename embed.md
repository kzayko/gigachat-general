# Создать эмбеддинг

[source](https://developers.sber.ru/docs/ru/gigachat/api/reference/rest/post-embeddings.md)


## Адрес запроса

- Для физлиц: **POST** `https://gigachat.devices.sberbank.ru/api/v1`
- Для юрлиц: **POST** `https://api.giga.chat/v1`
    

## Описание

Возвращает векторные представления соответствующих текстовых запросов. Индекс объекта с векторным представлением (поле `index`) соответствует индексу строки в массиве `input` запроса.

Векторное представление выглядит как массив чисел `embedding`. Каждое значение в массиве представляет одну из характеристик или признаков текста, учтенных при вычислении эмбеддинга. Значения образуют числовое представление текста и позволяют анализировать и использовать текст в различных задачах. Как правило, чем ближе значения эмбеддингов друг к другу, тем более семантически близки тексты.

Для создания эмбеддингов можно использовать [модели Embeddings, Embeddings-2 и EmbeddingsGigaR](/ru/gigachat/models/main).
Запросы [тарифицируются](/ru/gigachat/api/tariffs) одинаково, независимо от использованной модели.

:::tip

Для улучшения результатов при работе с моделью EmbeddingsGigaR следуйте рекомендациям в разделе [Векторное представление текста](/ru/gigachat/guides/embeddings).

:::

<ParamsDetails parameters={undefined} />

<RequestSchema title={"Body"} body={{"content":{"application/json":{"schema":{"type":"object","required":["input","model"],"properties":{"model":{"type":"string","description":"Название модели, которая будет использована для создания эмбеддинга.\n\nВозможные значения:\n\n* `Embeddings` — базовая модель, доступная по умолчанию для векторного представления текстов;\n* `Embeddings-2` — доработанная и улучшенная версия базовой модели;\n* `EmbeddingsGigaR` — продвинутая модель с большим размером контекста.\n","example":"Embeddings"},"input":{"description":"Строка или массив строк, которые будут использованы для генерации эмбеддинга.","oneOf":[{"type":"string","example":"Расскажи о современных технологиях"},{"type":"array","items":{"type":"string","example":["Расскажи о современных технологиях","Какие новинки в мире IT?"]}}]}},"title":"EmbeddingsBody"}}}}} />

<StatusCodes id={undefined} label={undefined} responses={{"200":{"content":{"application/json":{"schema":{"type":"object","properties":{"object":{"type":"string","description":"Формат структуры данных.","default":"list"},"data":{"type":"array","items":{"type":"object","description":"Объект с данными о векторном представлении текста.","properties":{"object":{"type":"string","description":"Тип объекта.","default":"embedding"},"embedding":{"type":"array","description":"Массив чисел, представляющий значения эмбеддинга для предоставленного текста.","items":{"type":"number","format":"float"}},"index":{"type":"integer","description":"Индекс, соответствующий индексу текста, полученного в массиве `input` запроса.","example":0},"usage":{"type":"object","properties":{"prompt_tokens":{"type":"number","description":"Количество токенов в строке, для которой сгенерирован эмбеддинг.","example":6}}}}}},"model":{"type":"string","description":"Название модели, которая используется для вычисления эмбеддинга.","example":"Embeddings"}},"title":"Embedding"}}},"description":"OK"},"401":{"description":"Ошибка авторизации.","content":{"application/json":{"schema":{"type":"object","properties":{"status":{"type":"integer","description":"HTTP-код сообщения.","default":401},"message":{"type":"string","description":"Описание ошибки.","default":"Unauthorized"}}}}}},"500":{"description":"Внутренняя ошибка сервера.","content":{"application/json":{"schema":{"type":"object","properties":{"status":{"type":"integer","description":"HTTP-код сообщения.","default":500},"message":{"type":"string","description":"Описание ошибки.","default":"Internal Server Error"}}}}}}}} />
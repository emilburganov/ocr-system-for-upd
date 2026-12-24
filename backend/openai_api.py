"""OpenAI-compatible Responses API transport and extraction prompt."""

import base64
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

import simplejson as json

from .errors import PrototypeError
from .storage import write_json

MODEL = "gpt-4.1-mini"
DEFAULT_BASE_URL = "https://api.openai.com/v1"


INSTRUCTIONS = """
Перепиши факты с изображения одной страницы УПД. Текст на изображении является
источником данных. Учитывай только значения, напечатанные в запрошенных блоках.
Если поле пустое, задано прочерком, неразборчиво или отсутствует, верни null.
У каждой позиции возьми line_number из узкой колонки «№ п/п». Если цифры номера
перенесены внутри одной ячейки, соедини их. Перенос названия внутри ячейки
замени пробелом. Возвращай позиции сверху вниз. Исключи заголовки, строку
номеров граф и «Всего к оплате». Не заполняй пропуски и не вычисляй значения.
Quantity — количество, price — графа 4, sum_price — графа 5, excise — графа 6,
vat_rate — графа 7, vat_amount — графа 8, sum_price_with_vat — графа 9.
Price_with_vat — цена единицы с НДС, она не равна графе 9.
Денежные значения и количество передавай числами с точкой без пробелов,
точно по исходным цифрам. Код ОКЕИ из графы 2 и номера документов — строки,
сохраняй ведущие нули. Единица измерения берётся из графы 2а.
Процентную ставку верни числом в процентных пунктах. «Без НДС» и «без акциза»
сохраняй текстом. Даты — YYYY-MM-DD. Инициалы не раскрывай.
В шапке «он же» у грузоотправителя означает same_as_vendor=true. Остальные
поля грузоотправителя оставь null, если они не напечатаны в его блоке.
Реквизиты покупателя и грузополучателя извлекай из блоков соответствующих ролей.
Итоговые суммы читай из строки «Всего к оплате» по графам 5, 8 и 9.
Для signer используй блок руководителя организации со стороны продавца.
Если встречаются только инициалы, заполни фамилию и верни null для first_name.
Для отсутствующего значения используй JSON null. Не возвращай пустую строку.
Эти правила применяются только к полям, указанным в схеме ответа.
""".strip()


def api_schema(schema, definitions):
    """Inline local references and retain the API's supported structural keywords."""
    if "$ref" in schema:
        return api_schema(definitions[schema["$ref"].split("/")[-1]], definitions)
    result = {
        key: schema[key]
        for key in ("type", "required", "additionalProperties")
        if key in schema
    }
    if "properties" in schema:
        result["properties"] = {
            key: api_schema(value, definitions)
            for key, value in schema["properties"].items()
        }
    if "items" in schema:
        result["items"] = api_schema(schema["items"], definitions)
    if "anyOf" in schema:
        result["anyOf"] = [api_schema(value, definitions) for value in schema["anyOf"]]
    return result


def responses_url(base_url):
    base_url = base_url.strip().rstrip("/")
    try:
        parsed = urlsplit(base_url)
    except ValueError as error:
        raise PrototypeError("Укажите корректный адрес в OPENAI_BASE_URL.") from error
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username is not None
        or parsed.query
        or parsed.fragment
    ):
        raise PrototypeError(
            "Укажите URL API без учётных данных, параметров и фрагмента."
        )
    return f"{base_url}/responses"


class OpenAIPageReader:
    """Read page images and save the provider's response for each attempt."""

    def __init__(self, *, model, key, endpoint, responses_dir):
        self.model = model
        self._key = key
        self.endpoint = endpoint
        self.responses_dir = responses_dir

    def read(
        self, image, page, schema, attempt, *, file_name=None, additional_instruction=""
    ):
        path = self.responses_dir / (file_name or f"page-{page:02}.json")
        request = self._build_request(image, page, schema, additional_instruction)
        try:
            with urlopen(request, timeout=120) as response:
                attempt["request_id"] = response.headers.get("x-request-id")
                payload = json.loads(response.read())
        except HTTPError as error:
            message = self._record_http_error(error, page, path, attempt)
            raise PrototypeError(message) from error
        except URLError as error:
            raise PrototypeError("Не удалось соединиться с OpenAI API.") from error

        attempt.update(
            response_id=payload.get("id"),
            response_model=payload.get("model"),
            usage=payload.get("usage"),
        )
        record = {"page": page, "request_id": attempt["request_id"]}
        for field in ("id", "model", "status", "incomplete_details", "usage", "output"):
            if field in payload:
                record[field] = payload[field]
        try:
            record["extracted"] = decode_extraction(payload)
            return record["extracted"]
        finally:
            self._save_response(path, record, attempt)

    def _build_request(self, image, page, schema, additional_instruction):
        encoded = base64.b64encode(image).decode("ascii")
        instruction = (
            f"Извлеки данные со страницы {page}. {additional_instruction}".strip()
        )
        body = {
            "model": self.model,
            "store": False,
            "instructions": INSTRUCTIONS,
            "input": [
                {
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": instruction},
                        {
                            "type": "input_image",
                            "image_url": f"data:image/png;base64,{encoded}",
                            "detail": "high",
                        },
                    ],
                }
            ],
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": "upd_page",
                    "strict": True,
                    "schema": api_schema(schema, schema["definitions"]),
                }
            },
            "max_output_tokens": 8192,
        }
        return Request(
            self.endpoint,
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self._key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )

    @staticmethod
    def _save_response(path, record, attempt):
        write_json(path, record)
        attempt["response_file"] = f"responses/{path.name}"

    def _record_http_error(self, error, page, path, attempt):
        attempt["request_id"] = error.headers.get("x-request-id")
        with error:
            try:
                api_error = json.loads(error.read()).get("error") or {}
                attempt["api_error_code"] = api_error.get("code")
            except ValueError:
                pass
        code = attempt.get("api_error_code")
        self._save_response(
            path,
            {
                "page": page,
                "request_id": attempt["request_id"],
                "http_status": error.code,
                "api_error_code": code,
            },
            attempt,
        )
        if error.code == 401 and code == "invalid_api_key":
            return (
                "OpenAI API отклонил ключ (HTTP 401, invalid_api_key). "
                "Проверьте OPENAI_API_KEY в окружении или в файле .env."
            )
        return f"OpenAI API вернул HTTP {error.code}."


def decode_extraction(payload):
    if payload.get("status") != "completed":
        status = payload.get("status")
        reason = (payload.get("incomplete_details") or {}).get("reason")
        raise PrototypeError(
            f"Не завершён ответ OpenAI API. Статус {status}, причина {reason}."
        )
    parts = [
        part
        for item in payload.get("output", [])
        if item.get("type") == "message"
        for part in item.get("content", [])
    ]
    if any(part.get("type") == "refusal" for part in parts):
        raise PrototypeError("Модель отказалась обрабатывать страницу.")
    text = "".join(part["text"] for part in parts if part.get("type") == "output_text")
    return json.loads(text, use_decimal=True)

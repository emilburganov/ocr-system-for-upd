"""Resolve the requested pages against the physical PDF page count."""

import re

from .errors import PrototypeError

DEFAULT_SELECTION = "sample"
PRESETS = {"sample", "first", "last", "interior", "all"}
PAGE_TOKEN = re.compile(r"(\d{1,9})(?:\s*-\s*(\d{1,9}))?")


def selection_tokens(selection):
    if not isinstance(selection, str) or not selection.strip() or len(selection) > 3000:
        raise PrototypeError("Укажите режим выбора страниц или список номеров.")
    value = selection.strip()
    if value in PRESETS:
        return value, []
    tokens = []
    for token in value.split(","):
        match = PAGE_TOKEN.fullmatch(token.strip())
        if match is None:
            raise PrototypeError(
                "Введите номера и диапазоны страниц через запятую, например 5,2,7-9."
            )
        start = int(match[1])
        end = int(match[2]) if match[2] else start
        if start == 0 or end == 0:
            raise PrototypeError("Нумерация страниц начинается с 1.")
        tokens.append((start, end))
    return value, tokens


def resolve_pages(selection, page_count):
    value, tokens = selection_tokens(selection)
    if page_count < 1:
        raise PrototypeError("В PDF нет страниц.")
    if value == "sample":
        return list(dict.fromkeys((1, min(2, page_count), page_count)))
    if value == "first":
        return [1]
    if value == "last":
        return [page_count]
    if value == "interior":
        if page_count < 3:
            raise PrototypeError("В PDF нет страниц между первой и последней.")
        return list(range(2, page_count))
    if value == "all":
        return list(range(1, page_count + 1))

    pages = {}
    for start, end in tokens:
        if max(start, end) > page_count:
            raise PrototypeError(
                f"В PDF {page_count} стр. Номер {max(start, end)} вне диапазона."
            )
        step = 1 if end >= start else -1
        for page in range(start, end + step, step):
            pages[page] = None
    return list(pages)

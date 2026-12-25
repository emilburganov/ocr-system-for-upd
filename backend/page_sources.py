"""Locate uniquely matching OCR regions without assigning speculative coordinates."""

from collections import Counter, defaultdict
from decimal import Decimal
from io import BytesIO

from PIL import Image

from .document import parse_quantity

LINE_FIELDS = (
    "line_number", "quantity", "unit_okei_code", "price",
    "sum_price", "vat_amount", "sum_price_with_vat",
)


def _key(value):
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        return Decimal(str(value))
    if isinstance(value, str):
        text = " ".join(value.casefold().split())
        number = parse_quantity(text)
        return number if number is not None else text
    return None


def _invoice_fields(fields, prefix="invoice"):
    for name, value in fields.items():
        path = f"{prefix}.{name}"
        if isinstance(value, dict):
            yield from _invoice_fields(value, path)
        elif value is not None:
            yield path, value


def locate_sources(page, data, records, shape):
    height, width = shape[:2]
    boxes = defaultdict(list)

    for polygon, text, confidence in records:
        x, y = zip(*polygon)
        box = (
            max(0, min(x) / width), max(0, min(y) / height),
            min(1, max(x) / width), min(1, max(y) / height),
        )
        if box[0] < box[2] and box[1] < box[3]:
            boxes[_key(text)].append((tuple(float(coordinate) for coordinate in box), confidence))

    sources = []
    invoice_fields = list(_invoice_fields(data.get("invoice", {})))
    invoice_counts = Counter(_key(value) for _, value in invoice_fields)
    for path, value in invoice_fields:
        matches = boxes.get(_key(value), [])
        if len(matches) == 1 and matches[0][1] >= 0.75 and invoice_counts[_key(value)] == 1:
            sources.append({"page": page, "field": path, "value": value, "box": matches[0][0]})

    for index, line in enumerate(data["lines"]):
        anchors = boxes.get(_key(line.get("description")), [])
        if len(anchors) != 1 or anchors[0][1] < 0.75:
            continue
        left, top, right, bottom = anchors[0][0]
        line_keys = {name: _key(line.get(name)) for name in LINE_FIELDS}
        counts = Counter(line_keys.values())

        for field in LINE_FIELDS:
            value = line.get(field)
            key = line_keys[field]
            if key is None or counts[key] != 1:
                continue
            matches = [
                (box, confidence) for box, confidence in boxes.get(key, [])
                if top <= (box[1] + box[3]) / 2 <= bottom and (box[2] <= left or box[0] >= right)
            ]
            if len(matches) == 1 and matches[0][1] >= 0.75:
                sources.append({
                    "page": page, "field": f"lines[{index}].{field}",
                    "value": value, "box": matches[0][0],
                })

    return sources


def page_preview(image):
    preview = Image.fromarray(image)
    buffer = BytesIO()
    preview.save(buffer, format="JPEG", quality=95)
    return buffer.getvalue()


def source_crop(preview, box):
    with Image.open(BytesIO(preview)) as image:
        width, height = image.size
        left, top, right, bottom = box
        area = (
            max(0, int(left * width) - 16), max(0, int(top * height) - 12),
            min(width, int(right * width) + 17), min(height, int(bottom * height) + 13),
        )
        buffer = BytesIO()
        image.crop(area).save(buffer, format="PNG")
        return buffer.getvalue()

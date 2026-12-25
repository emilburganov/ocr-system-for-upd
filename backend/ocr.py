"""Local OCR of RGB page images using a Cyrillic ONNX model."""

from functools import lru_cache
from os import getenv
from pathlib import Path

import numpy as np
from rapidocr_onnxruntime import RapidOCR

from .errors import PrototypeError

MAX_HINT_CHARS = 12_000


@lru_cache(maxsize=1)
def _engine():
    models = Path(getenv("UPD_OCR_MODEL_DIR", "/app/models"))
    recognizer = models / "cyrillic_PP-OCRv3_rec.onnx"
    dictionary = models / "cyrillic_dict.txt"
    if not recognizer.is_file() or not dictionary.is_file():
        raise PrototypeError("Не найдена модель RapidOCR или словарь. Проверьте UPD_OCR_MODEL_DIR.")
    return RapidOCR(
        use_det=True, use_cls=True, use_rec=True,
        rec_model_path=str(recognizer), rec_keys_path=str(dictionary),
        intra_op_num_threads=2, inter_op_num_threads=1,
    )


def orient_page(image: np.ndarray) -> np.ndarray:
    engine = _engine()
    bgr = np.ascontiguousarray(image[:, :, ::-1])
    boxes, _ = engine.text_det(bgr)
    if boxes is None or len(boxes) < 3:
        return image

    widths = np.ptp(boxes[:, :, 0], axis=1)
    heights = np.ptp(boxes[:, :, 1], axis=1)
    if np.count_nonzero(heights > widths * 1.5) <= len(boxes) / 2:
        return image

    # Text-line classification distinguishes the two possible quarter turns.
    rotated = np.ascontiguousarray(np.rot90(bgr))
    horizontal_boxes, _ = engine.text_det(rotated)
    if horizontal_boxes is not None and len(horizontal_boxes):
        crops = engine.get_crop_img_list(rotated, horizontal_boxes[:20])
        _, angles, _ = engine.text_cls(crops)
        if sum(angle == "180" and score >= 0.9 for angle, score in angles) > len(angles) / 2:
            return np.ascontiguousarray(np.rot90(image, 3))
    return np.ascontiguousarray(np.rot90(image))


def read_ocr(image: np.ndarray):
    """Return records in [box, text, confidence] format in image coordinates."""
    bgr = np.ascontiguousarray(image[:, :, ::-1])
    records, _ = _engine()(bgr, use_det=True, use_cls=True, use_rec=True)
    return records or []


def text_hint(records) -> str | None:
    text = "\n".join(text for _, text, _ in records)
    if len(text) > MAX_HINT_CHARS:
        text = text[:MAX_HINT_CHARS + 1].rpartition("\n")[0]
    return text or None


def read_text_hint(image: np.ndarray) -> str | None:
    return text_hint(read_ocr(image))

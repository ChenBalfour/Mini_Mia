"""CPU OCR with model weights bundled by rapidocr-onnxruntime 1.4.4."""

from functools import cache
from importlib.util import find_spec
from pathlib import Path
from threading import Lock


MODEL_NAME = "PP-OCRv4 · 本机 CPU"
_lock = Lock()


def available():
    return find_spec("rapidocr_onnxruntime") is not None


@cache
def _engine():
    import rapidocr_onnxruntime

    models = Path(rapidocr_onnxruntime.__file__).with_name("models")
    return rapidocr_onnxruntime.RapidOCR(
        det_model_path=str(models / "ch_PP-OCRv4_det_infer.onnx"),
        rec_model_path=str(models / "ch_PP-OCRv4_rec_infer.onnx"),
        cls_model_path=str(models / "ch_ppocr_mobile_v2.0_cls_infer.onnx"),
        det_use_cuda=False,
        rec_use_cuda=False,
        cls_use_cuda=False,
        intra_op_num_threads=2,
        inter_op_num_threads=1,
    )


def _reading_lines(result):
    boxes = []
    for points, text, _ in result:
        x = min(point[0] for point in points)
        top, bottom = min(point[1] for point in points), max(point[1] for point in points)
        boxes.append(((top + bottom) / 2, max(bottom - top, 1), x, text))

    lines = []
    for center, height, x, text in sorted(boxes):
        # OCR can return a separate box for a label and its right-aligned amount.
        if lines and abs(center - lines[-1][0]) <= 0.45 * min(height, lines[-1][1]):
            lines[-1][2].append((x, text))
        else:
            lines.append((center, height, [(x, text)]))
    return [" ".join(text for _, text in sorted(boxes_on_line)) for _, _, boxes_on_line in lines]


def read_lines(image):
    """Receive a Pillow image and return text lines in visual reading order."""
    with _lock:
        result, _ = _engine()(image)
    return _reading_lines(result or [])

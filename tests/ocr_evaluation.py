"""Evaluate the actual local OCR model on reproducible, synthetic Chinese receipts."""

from collections import Counter
from decimal import Decimal
from importlib.metadata import version
from io import BytesIO
import json
from pathlib import Path
import os
from random import Random
from statistics import median
from time import perf_counter

from openpyxl import load_workbook
from PIL import Image, ImageDraw, ImageFont

import ocr_local
from reimbursements import KINDS, export_reimbursements, group_receipts, recognize_image


FONT_PATHS = (
    Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/msyh.ttc",
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    Path("/System/Library/Fonts/PingFang.ttc"),
)
TITLE = {"payment": "付款成功", "invoice": "电子发票", "order": "订单详情"}
MERCHANT = {"payment": "商户名称", "invoice": "销售方名称", "order": "商家"}
TOTAL = {"payment": "付款金额", "invoice": "价税合计（小写）", "order": "实付金额"}
SCENARIOS = ["常规版式"] * 5 + ["标签金额分栏"] * 5 + ["低对比及压缩"] * 5 + ["发票晚开"] * 3 + ["同店同日歧义"] * 2


def draw_receipt(font, scenario, order, kind, amount):
    image = Image.new("RGB", (670, 560), "#fbfcff")
    draw = ImageDraw.Draw(image)
    heading = ImageFont.truetype(str(font), 37)
    text = ImageFont.truetype(str(font), 27 if scenario != "低对比及压缩" else 24)
    ink = "#333941" if scenario != "低对比及压缩" else "#82878d"
    merchant = "同日样例店" if scenario == "同店同日歧义" else f"样例餐饮{order + 21}号店"
    day = "2026年12月14日" if scenario == "发票晚开" and kind == "invoice" else "2026年12月11日"
    reference = f"MIA{20261211001 + order}"
    draw.rounded_rectangle((23, 24, 647, 536), radius=16, fill="#ffffff", outline="#d8e2ec", width=2)
    draw.text((49, 43), TITLE[kind], font=heading, fill="#24496c")
    draw.line((49, 103, 621, 103), fill="#d8e2ec", width=2)
    lines = [
        (f"{MERCHANT[kind]}：{merchant}", None),
        (f"日期：{day}", None),
        ("税额：￥2.30" if kind == "invoice" else "优惠：￥5.60", None),
        (TOTAL[kind], f"￥{amount}"),
    ]
    if kind != "invoice" or scenario == "发票晚开":
        lines.append((f"订单编号：{reference}", None))
    for row, (label, value) in enumerate(lines):
        y = 128 + row * 60
        if value and scenario == "标签金额分栏":
            draw.text((50, y), label, fill=ink, font=text)
            draw.text((615, y), value, anchor="rt", fill=ink, font=text)
        else:
            draw.text((50, y), f"{label}：{value}" if value else label, fill=ink, font=text)
    draw.text((51, 474), "模拟测试 · 非真实凭证", font=text, fill="#8392a1")
    with BytesIO() as output:
        if scenario == "低对比及压缩":
            image.resize((536, 448), Image.Resampling.LANCZOS).save(output, format="JPEG", quality=49)
        else:
            image.save(output, format="PNG")
        return output.getvalue()


def run():
    specified = os.environ.get("MINI_MIA_TEST_FONT")
    font = Path(specified) if specified else next((path for path in FONT_PATHS if path.is_file()), None)
    if font is None or not font.is_file():
        raise SystemExit("Set MINI_MIA_TEST_FONT to a local Chinese font.")

    samples = []
    truth = {}
    amounts_by_order = {}
    for order, scenario in enumerate(SCENARIOS):
        offsets = [Decimal("18.50"), Decimal("1.25"), Decimal("12.80")]
        offsets = offsets[order % 3:] + offsets[:order % 3]
        amounts = {kind: Decimal(80 + order * 3) + offset for kind, offset in zip(KINDS, offsets, strict=True)}
        if scenario == "同店同日歧义":
            amounts = {"payment": Decimal("137.80") + order, "invoice": Decimal("125.23"), "order": Decimal("130.05") + order}
        amounts_by_order[order] = amounts
        for kind, amount in amounts.items():
            image_id = f"img-{len(samples) + 1}"
            samples.append((image_id, draw_receipt(font, scenario, order, kind, amount)))
            truth[image_id] = (order, kind, f"{amount:.2f}", scenario)

    Random(91).shuffle(samples)
    stats = {scenario: Counter() for scenario in dict.fromkeys(SCENARIOS)}
    timings = []
    mismatches = []
    recognized = {}
    images = dict(samples)
    for image_id, image in samples:
        started = perf_counter()
        record = recognize_image(image, ocr_local.read_lines)
        timings.append(perf_counter() - started)
        recognized[image_id] = dict(record, id=image_id)
        order, kind, amount, scenario = truth[image_id]
        stats[scenario].update({"images": 1, "kind_correct": record["kind"] == kind, "amount_correct": record["amount"] == amount})
        if (record["kind"], record["amount"]) != (kind, amount):
            mismatches.append({"id": image_id, "scenario": scenario, "expected": [kind, amount], "actual": [record["kind"], record["amount"]], "text": record["text"]})

    groups = group_receipts(list(recognized.values()))
    complete = []
    mixed = []
    for group in groups:
        order_ids = {truth[key][0] for key in group}
        if len(order_ids) > 1:
            mixed.append(group)
            continue
        if len(group) == 3 and all(recognized[key]["amount"] is not None for key in group):
            complete.append((next(iter(order_ids)), {recognized[key]["kind"]: {"id": key, "amount": recognized[key]["amount"]} for key in group}))

    order_ids = {order for order, _ in complete}
    review_orders = [order + 1 for order in range(len(SCENARIOS)) if order not in order_ids]
    embedded = 0
    fee_correct = 0
    if complete:
        report = export_reimbursements([row for _, row in complete], images)
        with BytesIO(report) as data:
            workbook = load_workbook(data)
            sheet = workbook.active
            assert [cell.value for cell in sheet[1]] == ["费用", *KINDS.values()]
            embedded = len(sheet._images)
            fee_correct = sum(
                Decimal(str(sheet.cell(index, 1).value)) == min(amounts_by_order[order].values())
                for index, (order, _) in enumerate(complete, start=2)
            )
            workbook.close()

    print(json.dumps({
        "rapidocr": version("rapidocr-onnxruntime"), "onnxruntime": version("onnxruntime"),
        "scenarios": stats, "first_seconds": round(timings[0], 3), "median_warm_seconds": round(median(timings[1:]), 3),
        "total_ocr_seconds": round(sum(timings), 3), "complete_correct_order_groups": len(complete),
        "mixed_groups": mixed, "review_orders": review_orders, "fees_correct": fee_correct,
        "embedded_images": embedded, "mismatches": mismatches,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    run()

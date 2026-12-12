"""Local OCR, receipt matching and the reimbursement workbook."""

from contextlib import contextmanager
from datetime import date
from decimal import Decimal, InvalidOperation
from io import BytesIO
from itertools import combinations
import re
import unicodedata

from openpyxl import Workbook
from openpyxl.drawing.image import Image as SheetImage
from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, OneCellAnchor
from openpyxl.drawing.xdr import XDRPositiveSize2D
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils.units import pixels_to_EMU
from PIL import Image, ImageOps, UnidentifiedImageError


KINDS = {"payment": "付款截图", "invoice": "发票图片", "order": "水单"}
MAX_IMAGES = 100
MAX_IMAGE_BYTES = 12 * 1024 * 1024
MAX_EXPORT_BYTES = 180 * 1024 * 1024
IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
IMAGE_ID = re.compile(r"img-[1-9][0-9]{0,3}\Z")
AMOUNT_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d{1,9})(?:\.\d{1,2})?"
AMOUNT_TOKEN = re.compile(rf"(?:人民币|RMB|CNY|¥)?\s*({AMOUNT_NUMBER})\s*(?:元)?", re.I)
CURRENCY_TOKEN = re.compile(rf"(?:人民币|RMB|CNY|¥)\s*({AMOUNT_NUMBER})(?![\d.,:/-])|(?<![-\d.])({AMOUNT_NUMBER})\s*元(?![\d.])", re.I)
PAYMENT_SUCCESS = re.compile(r"^(?:支付|付款|交易)成功\s*:?\s*")
AMOUNT_LABELS = {
    "payment": (r"实付(?:款|金额)?|实际支付(?:金额)?|实际付款(?:金额)?", r"(?:付款|支付|交易|支出|转账)金额"),
    "invoice": (r"价税合计(?:\s*\(?小写\)?)?|发票金额", r"\(?小写\)?"),
    "order": (r"实付(?:款|金额)?|实际支付(?:金额)?|应付(?:金额)?", r"订单(?:金额|总额)|(?:商品|订单)合计"),
}
ORDER_REFERENCE = re.compile(r"(?:关联订单号|对应订单号|商户订单号|订单编号|订单号)\s*:?\s*([A-Za-z0-9][A-Za-z0-9_-]{5,47})")
SECONDARY_ORDER = re.compile(r"(?m)^\s*(?:(?:同日|近期|当天)\s*)?其他订单(?:记录|明细)?(?=\s|[(:：]|$)")
SECONDARY_REFERENCE = re.compile(r"(?:订单编号|订单号|单号)\s*:?\s*([A-Za-z0-9][A-Za-z0-9_-]{5,47})")
TRANSACTION_REFERENCE = re.compile(r"(?:交易单号|交易号)\s*:?\s*([A-Za-z0-9][A-Za-z0-9_-]{5,47})")
RECEIPT_DATE = re.compile(r"(?<!\d)(20\d{2})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})(?=\d{1,2}:|[^\d]|$)")
REVIEW_LABELS = {
    "refund": "有退款记录，请核对实际可报销金额",
    "multiple_orders": "有多笔订单或同单号出现多笔凭证",
    "merchant_conflict": "商家或门店信息冲突",
    "order_conflict": "订单号或交易日期冲突",
    "uncertain_match": "同笔交易的证据不足，请核对三张原图",
    "unconfirmed_payment": "凭证显示未付款或交易取消，请核对",
}


class ReimbursementError(ValueError):
    """An input or configuration error the user can fix."""


@contextmanager
def _receipt_image(data):
    if not data or len(data) > MAX_IMAGE_BYTES:
        raise ReimbursementError("单张图片须小于或等于 12 MB。")
    try:
        with Image.open(BytesIO(data), formats=["JPEG", "PNG", "WEBP"]) as original:
            if original.width * original.height > 30_000_000 or getattr(original, "is_animated", False):
                raise ReimbursementError("请选择普通静态截图，单张图片最多 3000 万像素。")
            yield original
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ReimbursementError("无法打开图片，请使用正常的 PNG、JPG 或 WebP 截图。") from exc


def _open_image(data, max_side):
    with _receipt_image(data) as original:
        image = ImageOps.exif_transpose(original).convert("RGBA")
        image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        background = Image.new("RGB", image.size, "white")
        background.paste(image, mask=image.getchannel("A"))
        return background


def recognize_image(data, adapter, enrich=None):
    if adapter is None:
        raise ReimbursementError("本地 OCR 尚未配置，可以先手动归组和填写金额。")
    image = _open_image(data, max_side=2600)
    try:
        lines = adapter(image)
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        raise ReimbursementError("本地 OCR 识别失败，请检查适配器或手动填写这张凭证。") from exc
    if not isinstance(lines, (list, tuple)) or not all(isinstance(line, str) for line in lines):
        raise ReimbursementError("本地 OCR 适配器应返回按阅读顺序排列的文本行。")
    return parse_receipt(lines, enrich)


def parse_amount(value):
    match = AMOUNT_TOKEN.fullmatch(unicodedata.normalize("NFKC", str(value)).strip())
    if match is None:
        return None
    try:
        return Decimal(match[1].replace(",", "")).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def _classify(text):
    if re.search(r"电子发票|增值税.{0,5}发票|发票号码|价税合计|开票日期|销售方信息", text):
        return "invoice"
    if re.search(r"订单详情|订单信息|下单时间|团购订单|消费水单|订单水单", text):
        return "order"
    if re.search(r"支付成功|付款成功|交易成功|付款凭证|支付凭证|账单详情|微信支付|支付宝|收款方|付款金额", text):
        return "payment"
    if re.search(r"美团|大众点评|订单编号|订单号", text):
        return "order"
    return "unknown"


def payment_success_amount(lines):
    amounts = set()
    for index, line in enumerate(lines):
        status = PAYMENT_SUCCESS.match(line)
        if status is None:
            continue
        value = line[status.end():]
        if not value and index + 1 < len(lines):
            value = lines[index + 1]
        if CURRENCY_TOKEN.search(value) and (amount := parse_amount(value)) is not None:
            amounts.add(amount)
    return amounts.pop() if len(amounts) == 1 else None


def _amount(lines, kind):
    if kind == "order":
        totals = set()
        for line in lines:
            if re.search(r"实付|共减", line):
                if total := re.search(rf"合计\s*[:：]?{AMOUNT_TOKEN.pattern}", line):
                    totals.add(parse_amount(total[1]))
        if len(totals) == 1:
            return totals.pop()
    for pattern in AMOUNT_LABELS.get(kind, ()):
        candidates = set()
        for index, line in enumerate(lines):
            label = re.search(pattern, line)
            if label is None:
                continue
            tail = line[label.end():].lstrip(" :：()小写")
            prefix = AMOUNT_TOKEN.match(tail)
            amount = parse_amount(prefix[0]) if prefix and not re.match(r"[\d.,:/-]", tail[prefix.end():]) else None
            if amount is None and not tail and index + 1 < len(lines):
                amount = parse_amount(lines[index + 1])
            if amount is not None:
                candidates.add(amount)
        if candidates:
            return next(iter(candidates)) if len(candidates) == 1 else None
    if kind == "payment" and (amount := payment_success_amount(lines)) is not None:
        return amount

    use_fallback = kind != "invoice" or not any("价税合计" in line or "小写" in line for line in lines)
    if use_fallback:
        explicit = {
            parse_amount(match[1] or match[2])
            for line in lines
            for match in CURRENCY_TOKEN.finditer(line)
        }
        if len(explicit) == 1:
            return next(iter(explicit))
    return None


def _merchant(lines, kind):
    if kind == "invoice":
        labels = r"销售方名称|销方名称|销售方|销方"
    else:
        labels = r"商户名称|商家名称|店铺名称|消费门店|交易对方|收款方|付钱给|付款给|支付给|门店|商户|商家"
    for index, line in enumerate(lines):
        match = re.fullmatch(rf"(?:{labels})(?:信息)?\s*(?::\s*)?(.*)", line)
        if not match:
            continue
        candidate = match[1].strip()
        if not candidate and index + 1 < len(lines):
            candidate = re.sub(r"^名称\s*:\s*", "", lines[index + 1])
        if 2 <= len(candidate) <= 80 and not re.search(r"[:¥]|税号|识别号|购买方|交易单号|金额|时间|^\d+$", candidate):
            return candidate
    if kind in ("payment", "order"):
        event = r"付款时间|支付时间|交易时间" if kind == "payment" else r"下单时间"
        for previous, current in zip(lines[:4], lines[1:5]):
            if re.match(event, current) and re.fullmatch(r"[\w（）()· .-]{2,48}", previous):
                if not re.search(r"截图|订单|详情|成功|编号|^\d+$", previous):
                    return previous
    return ""


def receipt_dates(text):
    values = []
    for match in RECEIPT_DATE.finditer(text):
        try:
            values.append(date(*map(int, match.groups())).isoformat())
        except ValueError:
            pass
    return list(dict.fromkeys(values))


def parse_receipt(raw_lines, enrich=None):
    lines = [unicodedata.normalize("NFKC", line).strip() for line in raw_lines if line.strip()]
    text = "\n".join(lines)
    kind = _classify(text)
    amount = _amount(lines, kind)
    sections = SECONDARY_ORDER.split(text, maxsplit=1)
    order_refs = {value.upper() for value in ORDER_REFERENCE.findall(sections[0])}
    transaction_refs = {value.upper() for value in TRANSACTION_REFERENCE.findall(text)}
    reasons = []
    if re.search(r"已退款|退款成功|退款完成|退款到账|退款金额|退款记录|部分退款|退款中|已退回", text):
        reasons.append("refund")
    if re.search(r"订单已取消|交易关闭|支付失败|付款失败|(?:当前状态|支付状态|订单状态)\s*:?\s*(?:待支付|未付款|未支付)", text):
        reasons.append("unconfirmed_payment")
    other_refs = {value.upper() for value in SECONDARY_REFERENCE.findall(sections[1])} if len(sections) == 2 else set()
    more_than_one = (len(order_refs) > 1
                     or bool(re.search(r"(?:同一|相同)单号.{0,18}(?:多笔|两笔)|另一笔|多笔订单", sections[0]))
                     or (len(sections) == 2 and (not other_refs or not order_refs or bool(other_refs & order_refs))))
    if more_than_one:
        reasons.append("multiple_orders")
    dates = receipt_dates(text)
    result = {
        "kind": kind,
        "amount": format(amount, "f") if amount is not None and not {"refund", "unconfirmed_payment"}.intersection(reasons) else None,
        "merchant": _merchant(lines, kind),
        "date": dates[0] if dates else "",
        "references": sorted(order_refs | transaction_refs),
        "order_references": sorted(order_refs),
        "review_reasons": reasons,
        "text": text[:6000],
    }
    return enrich(lines, result) if enrich else result


def _merchant_key(value):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", value)).casefold()


def _match_score(left, right):
    if set(left["references"]) & set(right["references"]):
        return 100
    merchant = _merchant_key(left["merchant"])
    if not merchant or merchant != _merchant_key(right["merchant"]):
        return 0
    same_date = bool(left["date"] and left["date"] == right["date"])
    same_amount = left["amount"] is not None and left["amount"] == right["amount"]
    dates_conflict = bool(left["date"] and right["date"] and not same_date)
    if dates_conflict and "invoice" not in (left["kind"], right["kind"]):
        return 0
    if same_date and same_amount:
        return 75
    if same_amount:
        return 60
    return 50 if same_date else 0


def _only_best(options):
    ordered = sorted(options, reverse=True)
    if ordered and ordered[0][0] > 0 and (len(ordered) == 1 or ordered[0][0] > ordered[1][0]):
        return ordered[0]
    return None


def group_receipts(documents):
    """Pair mutual, unambiguous best matches. Keep unresolved items visible for review."""
    if not isinstance(documents, list) or len(documents) > MAX_IMAGES:
        raise ReimbursementError("一次最多归组 100 张凭证。")
    indexed = {}
    for item in documents:
        if not isinstance(item, dict) or not IMAGE_ID.fullmatch(str(item.get("id", ""))):
            raise ReimbursementError("凭证编号无效，请重新选择图片。")
        kind = item.get("kind")
        if not isinstance(kind, str) or kind not in KINDS or item["id"] in indexed:
            continue
        refs = item.get("references", [])
        indexed[item["id"]] = {
            "kind": kind, "amount": parse_amount(item.get("amount")),
            "merchant": str(item.get("merchant") or "")[:150], "date": str(item.get("date") or "")[:10],
            "references": [str(ref)[:48] for ref in refs[:12]] if isinstance(refs, list) else [],
        }

    by_kind = {kind: [key for key, doc in indexed.items() if doc["kind"] == kind] for kind in KINDS}
    matches = []
    for left_ids, right_ids in combinations(by_kind.values(), 2):
        scores = {(left, right): _match_score(indexed[left], indexed[right]) for left in left_ids for right in right_ids}
        right_best = {right: _only_best((scores[left, right], left) for left in left_ids) for right in right_ids}
        for left in left_ids:
            best = _only_best((scores[left, right], right) for right in right_ids)
            if best and right_best[best[1]] == (best[0], left):
                matches.append((best[0], left, best[1]))

    groups = {key: {indexed[key]["kind"]: key} for key in indexed}
    membership = {key: key for key in indexed}
    for _, left, right in sorted(matches, key=lambda match: -match[0]):
        first, second = membership[left], membership[right]
        if groups[first].keys() & groups[second].keys():
            continue
        for kind, key in groups.pop(second).items():
            groups[first][kind] = key
            membership[key] = first
    return [list(group.values()) for group in groups.values()]


def assess_receipts(documents, verify=None):
    groups = group_receipts(documents)
    indexed = {}
    for doc in documents:
        kind = doc.get("kind")
        if isinstance(kind, str) and kind in KINDS:
            indexed.setdefault(doc["id"], doc)
    by_order = {}
    for key, doc in indexed.items():
        order_refs = doc.get("order_references", [])
        if isinstance(order_refs, list):
            for ref in {value for value in order_refs[:12] if isinstance(value, str)}:
                by_order.setdefault((doc["kind"], ref.upper()), set()).add(key)
    repeated = set().union(*(members for members in by_order.values() if len(members) > 1))
    reviews = []
    for group in groups:
        docs = [indexed[key] for key in group]
        reasons = set()
        for doc in docs:
            flags = doc.get("review_reasons", [])
            if isinstance(flags, list):
                reasons.update(flag for flag in flags if isinstance(flag, str) and flag in REVIEW_LABELS)
        if repeated.intersection(group):
            reasons.add("multiple_orders")
        merchants = {_merchant_key(str(doc.get("merchant") or "")[:150]) for doc in docs}
        merchants.discard("")
        if len(merchants) > 1 or any("另店" in str(doc.get("merchant") or "") for doc in docs):
            reasons.add("merchant_conflict")
        dates = {str(doc["date"]) for doc in docs if doc["kind"] != "invoice" and doc.get("date")}
        references = [
            {value.upper() for value in raw[:12] if isinstance(value, str)}
            for doc in docs if isinstance(raw := doc.get("order_references"), list) and raw
        ]
        references = [refs for refs in references if refs]
        if len(dates) > 1 or any(left.isdisjoint(right) for left, right in combinations(references, 2)):
            reasons.add("order_conflict")
        if len(group) == 3 and not reasons:
            shared_order = len(references) == 3 and bool(set.intersection(*references))
            verdict = verify(docs) if verify else None
            if verdict == "review" or (not shared_order and verdict != "same"):
                reasons.add("uncertain_match")
        if reasons:
            reviews.append({"members": group, "reasons": [REVIEW_LABELS[reason] for reason in sorted(reasons)]})
    return {"groups": groups, "reviews": reviews}


REVIEW_COLUMNS = {
    "group": "凭证组", "filename": "文件名", "kind": "凭证分类",
    "missing": "缺失字段或凭证", "state": "处理状态", "reason": "核对原因",
}


def _style_workbook_header(sheet):
    sheet.row_dimensions[1].height = 24
    for cell in sheet[1]:
        cell.fill = PatternFill("solid", fgColor="283650")
        cell.font = Font(bold=True, color="FFFFFF")
        cell.alignment = Alignment(vertical="center")


def export_reimbursements(rows, images, reviews=None):
    if reviews is not None and (not isinstance(reviews, list) or len(reviews) > MAX_IMAGES):
        raise ReimbursementError("核对清单格式无效。")
    if not isinstance(rows, list) or (not rows and not reviews) or len(rows) > MAX_IMAGES // len(KINDS):
        raise ReimbursementError("请先准备至少一组完整凭证。")
    book = Workbook()
    sheet = book.active
    sheet.title = "报销明细"
    sheet.append(["费用", *KINDS.values()])
    sheet.freeze_panes = "B2"
    sheet.column_dimensions["A"].width = 16
    for letter in ("B", "C", "D"):
        sheet.column_dimensions[letter].width = 40
    _style_workbook_header(sheet)

    used = set()
    for row_number, row in enumerate(rows, start=2):
        if not isinstance(row, dict) or row.keys() != KINDS.keys():
            raise ReimbursementError("每组必须包含一张付款截图、一张发票和一张水单。")
        amounts = []
        for column, kind in enumerate(KINDS, start=1):
            entry = row[kind]
            if not isinstance(entry, dict):
                raise ReimbursementError("凭证数据无效，请重新识别后重试。")
            key = str(entry.get("id", ""))
            value = parse_amount(entry.get("amount"))
            if not IMAGE_ID.fullmatch(key) or key in used or key not in images or value is None:
                raise ReimbursementError("同一凭证不能重复使用，且每张凭证都需要有效金额。")
            used.add(key)
            amounts.append(value)
            _embed_image(sheet, row_number, column, images[key])
        cost = sheet.cell(row_number, 1, float(min(amounts)))
        cost.number_format = '"¥"#,##0.00'
        cost.alignment = Alignment(vertical="center")
        sheet.row_dimensions[row_number].height = 180

    if reviews:
        review_sheet = book.create_sheet("识别与复核")
        review_sheet.append([*REVIEW_COLUMNS.values(), "原图"])
        review_sheet.freeze_panes = "A2"
        _style_workbook_header(review_sheet)
        for column, width in zip("ABCDEFG", (15, 30, 15, 32, 15, 64, 40), strict=True):
            review_sheet.column_dimensions[column].width = width
        reviewed = set()
        for entry in reviews:
            if not isinstance(entry, dict) or entry.keys() - {"id"} != REVIEW_COLUMNS.keys():
                raise ReimbursementError("核对清单字段不完整。")
            index = review_sheet.max_row + 1
            for position, key in enumerate(REVIEW_COLUMNS, 1):
                value = entry[key]
                if not isinstance(value, str) or len(value) > 450:
                    raise ReimbursementError("核对清单字段无效。")
                cell = review_sheet.cell(index, position, value)
                cell.data_type = "s"
                cell.alignment = Alignment(vertical="center", wrap_text=True)
            if "id" in entry:
                image_id = entry["id"]
                if not isinstance(image_id, str) or not IMAGE_ID.fullmatch(image_id) or image_id in reviewed or image_id not in images:
                    raise ReimbursementError("核对清单的凭证图片缺失或重复。")
                reviewed.add(image_id)
                try:
                    _embed_image(review_sheet, index, len(REVIEW_COLUMNS), images[image_id])
                    review_sheet.row_dimensions[index].height = 180
                except ReimbursementError:
                    review_sheet.cell(index, len(REVIEW_COLUMNS) + 1, "图片无法预览")
        review_sheet.auto_filter.ref = review_sheet.dimensions
        if not rows:
            book.active = review_sheet

    with BytesIO() as output:
        book.save(output)
        return output.getvalue()


def _embed_image(sheet, row, column, data):
    with _receipt_image(data) as original:
        width, height = original.size
        if original.format in ("PNG", "JPEG"):
            original.verify()
            buffer = BytesIO(data)
        else:
            converted = ImageOps.exif_transpose(original)
            width, height = converted.size
            buffer = BytesIO()
            converted.save(buffer, format="PNG")
            buffer.seek(0)
    evidence = SheetImage(buffer)
    max_width, max_height = 262, 218
    scale = min(max_width / width, max_height / height, 1)
    evidence.anchor = OneCellAnchor(
        _from=AnchorMarker(col=column, row=row - 1, colOff=pixels_to_EMU(8), rowOff=pixels_to_EMU(8)),
        ext=XDRPositiveSize2D(pixels_to_EMU(max(1, round(width * scale))), pixels_to_EMU(max(1, round(height * scale)))),
    )
    sheet.add_image(evidence)

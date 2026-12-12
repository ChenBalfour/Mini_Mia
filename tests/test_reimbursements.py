from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from io import BytesIO
import json
import random
from threading import Thread
import unittest
from unittest.mock import Mock, patch

from openpyxl import load_workbook
from PIL import Image

from receipt_model import checked_amount, enrich_receipt
from reimbursements import KINDS, ReimbursementError, assess_receipts, export_reimbursements, group_receipts, parse_receipt
from server import MiniMiaHandler, XLSX_TYPE


def make_image(color):
    with BytesIO() as output:
        Image.new("RGB", (40, 80), (color, 120, 170)).save(output, format="PNG")
        return output.getvalue()


def fake_local_ocr(image):
    group, variant = divmod(image.getpixel((0, 0))[0], 3)
    merchant = f"样例门店{group + 1}"
    reference = f"TEST-{group + 12345}"
    return [
        ["支付成功", f"商户名称：{merchant}", f"付款金额 ¥{104 + group}", f"商户订单号 {reference}"],
        ["电子发票", f"销售方名称：{merchant}", f"价税合计（小写）￥{80 + group}.25"],
        ["美团订单详情", f"商家：{merchant}", f"实付 {96 + group}", f"订单编号 {reference}"],
    ][variant] + ["2026年12月11日"]


def export_form(rows, images):
    boundary = "mini-mia-test-boundary"
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="rows"\r\n\r\n'.encode() + json.dumps(rows).encode() + b"\r\n"
    ]
    for key, image in images.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"; filename="source.png"\r\n'
            f'Content-Type: image/png\r\n\r\n'.encode() + image + b"\r\n"
        )
    return f"multipart/form-data; boundary={boundary}", b"".join(parts) + f"--{boundary}--\r\n".encode()


class ReimbursementTests(unittest.TestCase):
    @patch("receipt_model._ask")
    def test_payment_success_amount_ignores_coupon_and_skips_model(self, ask):
        lines = ["18:55", "支付成功", "￥250.00", "付钱给样例商户",
                 "已使用50.00元购物券满300元减50元", "完成"]
        result = parse_receipt(lines, enrich_receipt)
        self.assertEqual((result["kind"], result["amount"], result["merchant"]), ("payment", "250.00", "样例商户"))
        self.assertEqual(result["model_review"], "skipped")
        refund = parse_receipt([*lines, "已退款￥118.00"], enrich_receipt)
        self.assertEqual(refund["review_reasons"], ["refund"])
        self.assertIsNone(refund["amount"])
        ask.assert_not_called()

    def test_refund_and_multiple_orders_are_retained_for_review(self):
        refund = parse_receipt(["美团订单详情", "付款金额 ¥168.00", "已退款 ¥118.00"])
        multiple = parse_receipt(["外卖订单详情", "订单号 WD12345678", "实付金额 ¥48.25",
                                  "同日其他订单", "单号 WD12345678", "另一笔 ¥28.25"])
        separate = parse_receipt(["外卖订单详情", "订单号 WD12345678", "实付金额 ¥48.25",
                                  "同日其他订单", "单号 WD98765432", "另一笔 ¥28.25"])
        separate_payment = parse_receipt(["支付成功", "关联订单号 WD12345678", "付款金额 ¥47.39",
                                          "近期其他订单 (仅供参考)", "另一笔 ¥35.39", "单号 WD98765432"])
        same_line = parse_receipt(["外卖订单详情", "实付款 共减 ¥16.80 合计 ¥20.10"])
        self.assertEqual(refund["review_reasons"], ["refund"])
        self.assertIsNone(refund["amount"])
        self.assertEqual(multiple["review_reasons"], ["multiple_orders"])
        self.assertEqual(multiple["amount"], "48.25")
        self.assertEqual(separate["review_reasons"], [])
        self.assertEqual(separate["order_references"], ["WD12345678"])
        self.assertEqual(separate_payment["review_reasons"], [])
        self.assertEqual(same_line["amount"], "20.10")

    def test_model_amount_needs_the_right_label(self):
        lines = ["外卖订单详情", "共减 ¥16.80", "订单合计 ¥20.10"]
        receipt = parse_receipt(lines)
        self.assertEqual(checked_amount(lines, receipt, "16.80", "order", []), "20.10")
        self.assertEqual(checked_amount(lines, {"amount": None}, "20.10", "order", []), "20.10")
        self.assertIsNone(checked_amount(lines, receipt, "20.10", "order", ["unconfirmed_payment"]))

    def test_shared_order_does_not_override_conflicting_store(self):
        base = {"date": "2026-12-11", "amount": "42.00", "references": ["WD-123456"], "order_references": ["WD-123456"]}
        documents = [dict(base, id=f"img-{index}", kind=kind, merchant="原门店") for index, kind in enumerate(KINDS, 1)]
        model = Mock(return_value="same")
        self.assertEqual(assess_receipts(documents, model)["reviews"], [])
        model.assert_called_once()
        documents[1]["merchant"] = "发票另店"
        reviews = assess_receipts(documents, model)["reviews"]
        self.assertEqual(reviews, [{"members": ["img-1", "img-2", "img-3"], "reasons": ["商家或门店信息冲突"]}])
        model.assert_called_once()

    @patch("receipt_model._ask")
    def test_model_uses_only_values_present_in_ocr(self, ask):
        ask.return_value = {"kind": "order", "amount": 99, "merchant": "虚构门店", "date": 1, "flags": []}
        original = ["京东外卖", "本店烘焙", "共减 ¥16.80", "合计 ¥20.10"]
        result = parse_receipt(original, enrich_receipt)
        ask.assert_called_once()
        self.assertEqual(result["kind"], "order")
        self.assertIsNone(result["amount"])
        self.assertEqual(result["merchant"], "")
        self.assertEqual(result["date"], "")

    def test_labeled_amount_beats_discount_and_tax(self):
        order = parse_receipt(["美团订单详情", "原价 ¥140.00", "实付金额：¥79.30（券后）", "已优惠 ¥60.70"])
        invoice = parse_receipt(["电子发票", "金额￥78.30", "税额￥1.00", "价税合计（大写）柒拾玖元叁角", "小写￥79.30"])
        unknown = parse_receipt(["账单详情", "￥25.00", "￥30.00"])
        self.assertEqual((order["kind"], order["amount"]), ("order", "79.30"))
        self.assertEqual(invoice["amount"], "79.30")
        self.assertIsNone(unknown["amount"])

    def test_equal_matches_remain_separate(self):
        base = {"merchant": "相同门店", "date": "2026-12-11", "amount": "42.00", "references": []}
        docs = [dict(base, id="img-1", kind="invoice"), dict(base, id="img-2", kind="payment"), dict(base, id="img-3", kind="payment")]
        self.assertCountEqual(group_receipts(docs), [["img-1"], ["img-2"], ["img-3"]])

    def test_incomplete_and_reused_evidence_are_rejected(self):
        with self.assertRaises(ReimbursementError):
            export_reimbursements([{"payment": {"id": "img-1", "amount": "1"}}], {})
        full = {kind: {"id": "img-1", "amount": "0"} for kind in KINDS}
        with self.assertRaises(ReimbursementError):
            export_reimbursements([full], {"img-1": make_image(0)})

    def test_review_sheet_is_available_without_any_exportable_group(self):
        review = {"group": "第 1 组", "filename": "=PENDING.png", "kind": "付款截图", "missing": "金额、发票",
                  "state": "待核对", "reason": "有退款记录"}
        original = make_image(50)
        data = export_reimbursements([], {"img-1": original}, [dict(review, id="img-1")])
        workbook = load_workbook(BytesIO(data))
        try:
            self.assertEqual(workbook.active.title, "识别与复核")
            self.assertEqual(workbook["报销明细"].max_row, 1)
            self.assertEqual([cell.value for cell in workbook.active[2]], [*review.values(), None])
            self.assertEqual(workbook.active["B2"].data_type, "s")
            self.assertEqual(workbook.active["G1"].value, "原图")
            (picture,) = workbook.active._images
            self.assertEqual((picture.anchor._from.col, picture.anchor._from.row), (6, 1))
            self.assertEqual(picture._data(), original)
        finally:
            workbook.close()

    def test_batch_of_sixty_and_download(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), MiniMiaHandler) as server:
            server.ocr_adapter = None
            runner = Thread(target=server.serve_forever, daemon=True)
            runner.start()
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=10)

            def send(operation, data=None, content_type="application/json", token="1"):
                headers = {"Content-Type": content_type, "X-Mini-Mia": token}
                connection.request("GET" if data is None else "POST", f"/api/reimbursements/{operation}", data, headers)
                response = connection.getresponse()
                return response.status, response.getheader("Content-Type"), response.read()

            try:
                self.assertEqual(json.loads(send("status")[2]), {"ocrEnabled": False})
                self.assertEqual(send("recognize", make_image(0), "image/png")[0], 422)
                self.assertEqual(send("parse", b'"text"', token="")[0], 403)
                self.assertEqual(json.loads(send("parse", json.dumps("付款金额：¥0.00").encode())[2])["amount"], "0.00")
                server.ocr_adapter = fake_local_ocr
                self.assertEqual(json.loads(send("status")[2]), {"ocrEnabled": True})
                images = {f"img-{index + 1}": make_image(index) for index in range(60)}
                documents = {}
                for key, image in images.items():
                    status, _, response = send("recognize", image, "image/png")
                    self.assertEqual(status, 200)
                    documents[key] = dict(json.loads(response), id=key)

                shuffled = list(documents.values())
                random.Random(23).shuffle(shuffled)
                status, _, response = send("group", json.dumps(shuffled).encode())
                self.assertEqual(status, 200)
                groups = json.loads(response)["groups"]
                self.assertEqual(len(groups), 20)
                expected = {frozenset(f"img-{index + offset}" for offset in (1, 2, 3)) for index in range(0, 60, 3)}
                self.assertEqual({frozenset(group) for group in groups}, expected)

                rows = []
                for group in groups:
                    row = {documents[key]["kind"]: {"id": key, "amount": documents[key]["amount"]} for key in group}
                    rows.append(row)
                content_type, body = export_form(rows, images)
                status, content_type, result = send("export", body, content_type)
                self.assertEqual((status, content_type), (200, XLSX_TYPE))
                workbook = load_workbook(BytesIO(result))
                sheet = workbook.active
                self.assertEqual([cell.value for cell in sheet[1]], ["费用", "付款截图", "发票图片", "水单"])
                self.assertEqual(sheet.max_row, 21)
                self.assertEqual(sorted(cell[0].value for cell in sheet.iter_rows(min_row=2)), [80.25 + index for index in range(20)])
                self.assertEqual(len(sheet._images), 60)
                self.assertEqual({image.anchor._from.col for image in sheet._images}, {1, 2, 3})
                workbook.close()
            finally:
                connection.close()
                server.shutdown()
                runner.join()


if __name__ == "__main__":
    unittest.main()

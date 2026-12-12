import json
import unittest
from unittest.mock import patch

import sku_model


class SkuModelTests(unittest.TestCase):
    @patch.object(sku_model, "available", return_value=True)
    @patch.object(sku_model, "_request")
    def test_selects_literal_codes_in_source_order(self, request, available):
        request.return_value = {"choices": [{"message": {"content": '{"indices":[3,1,3]}'}, "finish_reason": "stop"}]}
        self.assertEqual(sku_model.extract("００１２，ORDER9，Ab-003"), ["0012", "Ab-003"])
        sent = json.loads(request.call_args.kwargs["payload"]["messages"][-1]["content"])
        self.assertEqual(sent["candidates"], [[1, "0012"], [2, "ORDER9"], [3, "Ab-003"]])
        self.assertEqual(set(sent), {"input", "candidates"})

    @patch.object(sku_model, "available", return_value=True)
    @patch.object(sku_model, "_request")
    def test_rejects_out_of_range_candidate(self, request, available):
        request.return_value = {"choices": [{"message": {"content": '{"indices":[99]}'}, "finish_reason": "stop"}]}
        with self.assertRaises(sku_model.SkuModelError):
            sku_model.extract("SKU: AB-003")

    @patch.object(sku_model, "available", return_value=False)
    @patch.object(sku_model, "_request")
    def test_unavailable_model_does_not_trigger_a_fallback(self, request, available):
        with self.assertRaises(sku_model.SkuModelError):
            sku_model.extract("SKU: AB-003")
        request.assert_not_called()

    @patch.object(sku_model, "_request")
    def test_explicit_logistics_and_payment_codes_are_not_model_candidates(self, request):
        self.assertEqual(sku_model.extract("这里只列运单 SF671234500 和付款流水 PAY-783403，没有列出商品编码。"), [])
        request.assert_not_called()

    def test_sku_label_can_disambiguate_reused_identifier(self):
        data = "订单号 REF-8；商品货号 REF-8 / CUP-21；物流单号 SF5558 / SF5559"
        self.assertEqual(sku_model._candidate_codes(data), ["REF-8", "CUP-21"])

    def test_jd_prefix_is_resolved_by_field_context(self):
        data = "补货 SKU 为 000782 和 JD-BOX-781；京东运单号 JD202612110054，已入库。"
        self.assertEqual(sku_model._candidate_codes(data), ["000782", "JD-BOX-781"])

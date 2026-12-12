const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const context = vm.createContext({});
vm.runInContext(fs.readFileSync(path.join(__dirname, "../sku.js"), "utf8"), context);
const extractSkus = text => Array.from(context.extractSkus(text));

test("formats SKU lists with either comma or semicolon without affecting the codes", () => {
  const ids = ["0002", "SKU-A7"];
  assert.equal(context.formatSkus(ids, "lines"), "0002\nSKU-A7");
  assert.equal(context.formatSkus(ids, "commas"), "0002,SKU-A7");
  assert.equal(context.formatSkus(ids, "commasZh"), "0002，SKU-A7");
  assert.equal(context.formatSkus(ids, "semicolons"), "0002;SKU-A7");
  assert.equal(context.formatSkus(ids, "semicolonsZh"), "0002；SKU-A7");
});

test("extracts labeled SKUs, retains zeroes and stable order, and drops duplicates", () => {
  assert.deepEqual(extractSkus("名称 水杯，SKU: ００１２, SK-A21；SKU 编码=SKU-B19\n货号: 0012"), ["0012", "SK-A21", "SKU-B19"]);
  assert.deepEqual(extractSkus("SKU: AB1, SKU: AB2"), ["AB1", "AB2"]);
});

test("copies only the SKU column from a spreadsheet paste", () => {
  assert.deepEqual(extractSkus("品名\t商品编码\t订单号\n水杯\t0001\t23456789\n杯盖\tJP_A1\t55667788"), ["0001", "JP_A1"]);
});

test("falls back to plausible IDs and skips ordinary amounts, dates and phone numbers", () => {
  assert.deepEqual(extractSkus("电话:13800138000  日期:20261211  金额:12345678.00AB  001235678  TM-209-A TM-209-A"), ["001235678", "TM-209-A"]);
  assert.deepEqual(extractSkus("这段文字没有编号"), []);
});

test("reads several SKUs after one label in a mixed sentence", () => {
  assert.deepEqual(extractSkus("这次要的 SKU 分别是（00123、00124）和 ABC-125 / AB_126，另外还有 00123，数量 20 件。"), ["00123", "00124", "ABC-125", "AB_126"]);
  assert.deepEqual(extractSkus("SKU码有 001 002 ｜ 003；货号：X9-A、X9-B。"), ["001", "002", "003", "X9-A", "X9-B"]);
  assert.deepEqual(extractSkus("采购 SKU 为 A、B 和 C；用 SKU: AB1 和 AB2"), ["A", "B", "C", "AB1", "AB2"]);
});

test("does not use the whole sentence as a list of SKUs", () => {
  const text = "商品名称 iPhone15，订单号 123456789、987654321，SKU 为 00028 和 TM-A29，运单号 SF1234567890 / SF1234567891，单价 179.50 元。";
  assert.deepEqual(extractSkus(text), ["00028", "TM-A29"]);
  assert.deepEqual(extractSkus("日期 2026/12/11，电话 13800138000，金额 12345678.00；货号 A21 和 A22，另一个编号 TM-023。"), ["A21", "A22", "TM-023"]);
});

test("reads multiple identifiers in the SKU column and prefers it to a generic item-number column", () => {
  assert.deepEqual(extractSkus("商品编号\tSKU 编号\t订单号\nABCD993\t0001 / 0002\t23456789\nABCD994\tJP_A1、0001\t55667788"), ["0001", "0002", "JP_A1"]);
});

test("keeps a JD-prefixed SKU when a labeled JD waybill occurs in the same sentence", () => {
  assert.deepEqual(extractSkus("补货 SKU 为 000782 和 JD-BOX-781；京东运单号 JD202612110054，已入库。"), ["000782", "JD-BOX-781"]);
});
test("smart mode accepts only explicit SKU lists and unambiguous spreadsheet columns", () => {
  const read = text => Array.from(context.simpleSkuList(text));
  assert.deepEqual(read("SKU：\n0012\n0013"), ["0012", "0013"]);
  assert.deepEqual(read("SKU 分别是 00123876、00123877 和 CUP-A23\n货号：JD-BOX-781；CUP-A23"),
    ["00123876","00123877","CUP-A23","JD-BOX-781"]);
  assert.deepEqual(read("商品名\tSKU\t订单号\n小杯\t00001\t12345678\n大杯\tCUP-2\t12345679"), ["00001", "CUP-2"]);
  assert.deepEqual(read("SKU：００１２；0024;HD-001，0012。"), ["0012","0024","HD-001"]);
});

test("smart mode defers contextual and conflicting inputs to the model", () => {
  for (const value of ["旧货号：0012，新货号：0013", "SKU: A12；运单号 JD12345678",
    "SKU: 0012、0013 中仅保留第二款", "SKU: 0012；订单号：12345678", "SKU\t状态\n0012\t已取消",
    "JD1234567890", "SKU: 商品名称", "SKU: 0012，价格 38 元"]) {
    assert.equal(context.simpleSkuList(value), null, value);
  }
});

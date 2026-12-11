"""Inspect an Excel worksheet and split its rows into one workbook per supplier."""

from contextlib import contextmanager
from io import BytesIO
from itertools import chain
import re
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZipFile

from defusedxml.common import DefusedXmlException
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import InvalidFileException


MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_EXPANDED_BYTES = 150 * 1024 * 1024
SUPPLIER_HEADERS = (
    "供应商名称", "供应商", "供货商名称", "供货商", "suppliername", "supplier",
    "vendorname", "vendor", "供应商编码", "供应商编号", "supplierid", "vendorid",
)
TOTAL_LABELS = {"合计", "总计", "小计", "汇总", "total", "subtotal", "grandtotal"}


class RebateError(ValueError):
    """An input issue the user can fix in the workbook or form."""


def _key(value):
    return re.sub(r"[\s_-]+", "", str(value)).casefold()


@contextmanager
def _workbook(data, *, values_only):
    with BytesIO(data) as stream:
        try:
            book = load_workbook(stream, read_only=True, data_only=values_only, keep_links=False)
            try:
                yield book
            finally:
                book.close()
        except (BadZipFile, DefusedXmlException, InvalidFileException, KeyError, OSError, ParseError) as exc:
            raise RebateError("无法读取工作簿。请用 Excel 或 WPS 打开并另存为 .xlsx 后重试。") from exc


def _validate_package(data):
    if not data or len(data) > MAX_UPLOAD_BYTES:
        raise RebateError("请选择一个不超过 25 MB 的 .xlsx 文件。")

    try:
        with ZipFile(BytesIO(data)) as archive:
            if sum(entry.file_size for entry in archive.infolist()) > MAX_EXPANDED_BYTES:
                raise RebateError("工作簿解包后超过 150 MiB，请删减无关工作表后重试。")
    except BadZipFile as exc:
        raise RebateError("无法识别该文件，请上传未加密的 .xlsx 工作簿。") from exc


def _select_sheet(book, name):
    visible_sheets = [sheet.title for sheet in book.worksheets if sheet.sheet_state == "visible"]
    if not visible_sheets:
        raise RebateError("工作簿里没有可读取的工作表。")
    selected = name or visible_sheets[0]
    if selected not in visible_sheets:
        raise RebateError("请选择工作簿里可见的工作表。")
    sheet = book[selected]
    sheet.reset_dimensions()
    return sheet, visible_sheets


def _header(sheet, row_number):
    if row_number < 1 or (sheet.max_row is not None and row_number > sheet.max_row):
        raise RebateError("表头行超出工作表范围，请输入正确的 Excel 行号。")
    return next(sheet.iter_rows(min_row=row_number, max_row=row_number), ())


def inspect_workbook(data, sheet_name="", header_row=1):
    """Return visible sheets and column labels without exposing data rows."""
    _validate_package(data)
    with _workbook(data, values_only=True) as book:
        sheet, visible_sheets = _select_sheet(book, sheet_name)
        headers = _header(sheet, header_row)
        columns = []
        candidates = {}
        for index, cell in enumerate(headers, start=1):
            name = str(cell.value).strip() if cell.value is not None else ""
            if not name:
                continue
            columns.append({"index": index, "label": f"{get_column_letter(index)} 列 · {name}"})
            candidates.setdefault(_key(name), index)

        supplier_column = next((candidates[label] for label in SUPPLIER_HEADERS if label in candidates), None)
        return {
            "sheets": visible_sheets,
            "sheet": sheet.title,
            "columns": columns,
            "supplierColumn": supplier_column,
        }


def _group_rows(source_sheet, value_sheet, header_row, supplier_column):
    groups = {}
    skipped = 0
    source_rows = source_sheet.iter_rows(min_row=header_row + 1)
    value_rows = value_sheet.iter_rows(min_row=header_row + 1)

    for row_number, (source, values) in enumerate(zip(source_rows, value_rows, strict=True), header_row + 1):
        if not any(cell.value is not None for cell in source):
            continue

        supplier_cell = values[supplier_column - 1] if len(values) >= supplier_column else None
        supplier_value = supplier_cell.value if supplier_cell is not None else None
        supplier = str(supplier_value).strip() if supplier_value is not None else ""
        supplier_is_formula = len(source) >= supplier_column and source[supplier_column - 1].data_type == "f"
        if supplier_is_formula and supplier_value is None:
            raise RebateError(f"第 {row_number} 行的供应商公式没有可读取的结果，请在 Excel 中重算并保存。")
        if supplier_cell is not None and supplier_cell.data_type == "e":
            raise RebateError(f"第 {row_number} 行的供应商单元格是 Excel 错误值，请修正后重试。")
        if not supplier or _key(supplier) in TOTAL_LABELS:
            skipped += 1
            continue

        for original, cached in zip(source, values, strict=True):
            if original.data_type == "f" and cached.value is None:
                raise RebateError(f"{original.coordinate} 的公式没有可读取的结果，请在 Excel 中重算并保存。")
        groups.setdefault(supplier, []).append(values)

    if not groups:
        raise RebateError("没有找到包含供应商的明细行，请检查工作表、表头行和供应商列。")
    return groups, skipped


def _write_supplier(headers, rows, epoch):
    book = Workbook()
    book.epoch = epoch
    sheet = book.active
    sheet.title = "返利明细"
    sheet.freeze_panes = "A2"
    header_font = Font(bold=True)
    for row_number, row in enumerate(chain((headers,), rows), start=1):
        for index, cell in enumerate(row, start=1):
            if cell.value is None:
                continue
            target = sheet.cell(row=row_number, column=index, value=cell.value)
            if isinstance(cell.value, str):
                # Keep literal text, including strings that start with '='.
                target.data_type = "e" if cell.data_type == "e" else "s"
            target.number_format = cell.number_format
            if row_number == 1:
                target.font = header_font

    with BytesIO() as result:
        book.save(result)
        return result.getvalue()


def split_workbook(data, sheet_name, header_row, supplier_column):
    """Return ZIP bytes, supplier count and number of excluded non-empty rows."""
    _validate_package(data)
    with _workbook(data, values_only=True) as cached, _workbook(data, values_only=False) as source:
        value_sheet, _ = _select_sheet(cached, sheet_name)
        headers = _header(value_sheet, header_row)
        if not (1 <= supplier_column <= len(headers)) or headers[supplier_column - 1].value in (None, ""):
            raise RebateError("请选择表头中的供应商列。")

        source_sheet = source[value_sheet.title]
        source_sheet.reset_dimensions()
        groups, skipped = _group_rows(source_sheet, value_sheet, header_row, supplier_column)
        with BytesIO() as result:
            with ZipFile(result, "w") as archive:
                for index, (supplier, rows) in enumerate(groups.items(), start=1):
                    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", supplier)[:60].rstrip(" .")
                    archive.writestr(f"{index:03d}-{name or '供应商'}.xlsx", _write_supplier(headers, rows, cached.epoch))
            return result.getvalue(), len(groups), skipped

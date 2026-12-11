"""Run the Mini_Mia tutorial and spreadsheet endpoints on localhost."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from rebates import MAX_UPLOAD_BYTES, RebateError, inspect_workbook, split_workbook


XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/chat.js": ("chat.js", "text/javascript; charset=utf-8"),
    "/rebates.js": ("rebates.js", "text/javascript; charset=utf-8"),
}


class MiniMiaHandler(BaseHTTPRequestHandler):
    def _send(self, status, payload, content_type, headers=()):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(payload)

    def _json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def do_GET(self):
        asset = STATIC_FILES.get(urlsplit(self.path).path)
        if asset is None:
            self.send_error(404)
            return
        filename, content_type = asset
        self._send(200, Path(__file__).with_name(filename).read_bytes(), content_type)

    def do_POST(self):
        route = urlsplit(self.path)
        if route.path not in {"/api/rebates/inspect", "/api/rebates/split"}:
            self._json(404, {"error": "找不到该接口。"})
            return
        if self.headers.get_content_type() != XLSX_TYPE:
            self._json(415, {"error": "请上传 .xlsx 文件。"})
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            params = parse_qs(route.query)
            header_row = int(params.get("headerRow", ["1"])[0])
            supplier_column = int(params.get("supplierColumn", ["0"])[0])
        except ValueError:
            self._json(400, {"error": "表头行和供应商列必须使用数字。"})
            return
        if length not in range(1, MAX_UPLOAD_BYTES + 1):
            self._json(413, {"error": "请选择一个不超过 25 MB 的 .xlsx 文件。"})
            return

        data = self.rfile.read(length)
        sheet_name = params.get("sheet", [""])[0]
        try:
            if route.path == "/api/rebates/inspect":
                payload = inspect_workbook(data, sheet_name, header_row)
            else:
                archive, supplier_count, skipped_rows = split_workbook(data, sheet_name, header_row, supplier_column)
        except RebateError as exc:
            self._json(422, {"error": str(exc)})
            return

        if route.path == "/api/rebates/inspect":
            self._json(200, payload)
        else:
            self._send(200, archive, "application/zip", (
                ("Content-Disposition", 'attachment; filename="rebates-by-supplier.zip"'),
                ("X-Supplier-Count", str(supplier_count)),
                ("X-Skipped-Rows", str(skipped_rows)),
            ))

    def log_request(self, code="-", size="-"):
        # Workbook names and worksheet names can contain private business data.
        return


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", args.port), MiniMiaHandler) as server:
        print(f"Mini_Mia: http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()

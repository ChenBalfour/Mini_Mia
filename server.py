"""Run the Mini_Mia tutorial and reimbursement endpoints on localhost."""

import argparse
import atexit
from http.client import HTTPConnection, HTTPException
import os
import webbrowser
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import import_module
import json
from pathlib import Path
from urllib.parse import urlsplit

import local_runtime
import ocr_local
import receipt_model
import sku_model
from reimbursements import (
    IMAGE_ID, IMAGE_TYPES, MAX_EXPORT_BYTES, MAX_IMAGE_BYTES, MAX_IMAGES,
    ReimbursementError, assess_receipts, export_reimbursements, parse_receipt, recognize_image,
)


XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/workspace.js": ("workspace.js", "text/javascript; charset=utf-8"),
    "/reimbursements.js": ("reimbursements.js", "text/javascript; charset=utf-8"),
    "/sku.js": ("sku.js", "text/javascript; charset=utf-8"),
}


def read_export_form(content_type, body):
    message = BytesParser(policy=policy.default).parsebytes(
        f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("ascii") + body,
    )
    if not message.is_multipart():
        raise ReimbursementError("找不到报销表中的凭证图片。")
    images = {}
    manifest = None
    reviews = None
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition") or ""
        payload = part.get_payload(decode=True)
        if name == "rows" and manifest is None:
            manifest = json.loads(payload)
        elif name == "reviews" and reviews is None:
            reviews = json.loads(payload)
        elif IMAGE_ID.fullmatch(name) and name not in images and part.get_content_type() in IMAGE_TYPES:
            images[name] = payload
        else:
            raise ReimbursementError("报销表有无效或重复的图片字段。")
    if manifest is None or len(images) > MAX_IMAGES:
        raise ReimbursementError("报销凭证数量有误，请重新选择导出范围。")
    return manifest, images, reviews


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
        path = urlsplit(self.path).path
        if path == "/api/desktop":
            self._json(200, {"app": "Mini_Mia", "version": "1.1", "desktop": local_runtime.managed})
            return
        if path == "/api/sku/status":
            self._json(200, {"ready": local_runtime.listening() and sku_model.available(),
                             "installed": local_runtime.installed(), "model": sku_model.MODEL_NAME})
            return
        if path == "/api/reimbursements/status":
            adapter = self.server.ocr_adapter
            state = {"ocrEnabled": adapter is not None}
            if adapter is ocr_local.read_lines:
                state["ocrModel"] = ocr_local.MODEL_NAME
            if getattr(self.server, "receipt_enricher", None) is not None:
                state["localReview"] = local_runtime.installed() or (local_runtime.listening() and sku_model.available())
            self._json(200, state)
            return
        asset = STATIC_FILES.get(path)
        if asset is None:
            self.send_error(404)
            return
        filename, content_type = asset
        self._send(200, Path(__file__).with_name(filename).read_bytes(), content_type)

    def do_POST(self):
        route = urlsplit(self.path).path
        content_type = self.headers.get_content_type()
        limits = {
            "/api/reimbursements/recognize": (IMAGE_TYPES, MAX_IMAGE_BYTES),
            "/api/reimbursements/parse": ({"application/json"}, 64 * 1024),
            "/api/reimbursements/group": ({"application/json"}, 256 * 1024),
            "/api/reimbursements/export": ({"multipart/form-data"}, MAX_EXPORT_BYTES),
            "/api/sku/extract": ({"application/json"}, 32 * 1024),
        }
        if route not in limits:
            self._json(404, {"error": "找不到该接口。"})
            return
        if self.headers.get("X-Mini-Mia") != "1":
            self._json(403, {"error": "请从本机 Mini_Mia 页面操作。"})
            return
        allowed_types, limit = limits[route]
        if content_type not in allowed_types:
            self._json(415, {"error": "文件类型或请求格式不支持。"})
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._json(400, {"error": "请求长度无效。"})
            return
        if not 0 < length <= limit:
            self._json(413, {"error": "文件为空或请求太大，请缩小单张图片或分批处理。"})
            return

        data = self.rfile.read(length)
        try:
            if route == "/api/sku/extract":
                self._json(200, {"skus": sku_model.extract(json.loads(data)), "model": sku_model.MODEL_NAME})
            elif route == "/api/reimbursements/recognize":
                self._json(200, recognize_image(data, self.server.ocr_adapter, getattr(self.server, "receipt_enricher", None)))
            elif route == "/api/reimbursements/parse":
                value = json.loads(data)
                if not isinstance(value, str):
                    raise ReimbursementError("请输入凭证上的文字。")
                self._json(200, parse_receipt(value[:12000].splitlines(), getattr(self.server, "receipt_enricher", None)))
            elif route == "/api/reimbursements/group":
                self._json(200, assess_receipts(json.loads(data), getattr(self.server, "receipt_verifier", None)))
            else:
                rows, images, reviews = read_export_form(self.headers["Content-Type"], data)
                output = export_reimbursements(rows, images, reviews)
                self._send(200, output, XLSX_TYPE, (
                    ("Content-Disposition", 'attachment; filename="reimbursements.xlsx"'),
                ))
        except (ReimbursementError, sku_model.SkuModelError) as exc:
            self._json(422, {"error": str(exc)})
        except (json.JSONDecodeError, UnicodeError, TypeError, ValueError):
            self._json(400, {"error": "请求内容无法读取，请重新选择或填写凭证。"})

    def log_request(self, code="-", size="-"):
        # Keep local receipt requests out of access logs.
        return


class DesktopServer(ThreadingHTTPServer):
    # Prevent a second Windows instance from sharing an existing listener.
    allow_reuse_address = False


def existing_desktop(port):
    conn = HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        conn.request("GET", "/api/desktop")
        return json.loads(conn.getresponse().read(512)) == {"app": "Mini_Mia", "version": "1.1", "desktop": True}
    except (OSError, HTTPException, ValueError):
        return False
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--desktop", action="store_true", help="Start the model on demand")
    parser.add_argument("--no-browser", action="store_true")
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--ocr-adapter", metavar="MODULE:FUNCTION", help="Use another local Python OCR function")
    options.add_argument("--no-ocr", action="store_true", help="Run with manual receipt entry only")
    args = parser.parse_args()
    if args.desktop:
        local_runtime.managed = True
        atexit.register(local_runtime.stop)
        os.environ["OPENBLAS_NUM_THREADS"] = "1"
        os.environ["OMP_NUM_THREADS"] = "2"
    adapter = ocr_local.read_lines if not args.no_ocr and ocr_local.available() else None
    if args.ocr_adapter:
        module, separator, name = args.ocr_adapter.partition(":")
        if not separator or not module or not name:
            parser.error("--ocr-adapter must use MODULE:FUNCTION")
        try:
            adapter = getattr(import_module(module), name)
        except (ImportError, AttributeError) as exc:
            parser.error(f"Cannot load OCR adapter: {exc}")
        if not callable(adapter):
            parser.error("The OCR adapter must be a Python function")
    ports = range(8000, 8010) if args.desktop and args.port == 8000 else [args.port]
    for port in ports:
        try:
            factory = DesktopServer if args.desktop else ThreadingHTTPServer
            httpd = factory(("127.0.0.1", port), MiniMiaHandler)
            break
        except OSError as exc:
            if args.desktop and existing_desktop(port):
                url = f"http://127.0.0.1:{port}/"
                print(f"Mini_Mia 已在运行 {url}")
                if not args.no_browser:
                    webbrowser.open(url)
                return
            if port == ports[-1]:
                parser.error(f"本机端口无法使用，请指定其他端口，例如 --port 8100。{exc}")
    with httpd as server:
        server.ocr_adapter = adapter
        server.receipt_enricher = receipt_model.enrich_receipt
        server.receipt_verifier = receipt_model.verify_group
        print(f"Mini_Mia: http://127.0.0.1:{server.server_port}/", flush=True)
        if args.desktop:
            print("请保留此窗口，按 Ctrl + C 停止服务。", flush=True)
            print("Qwen3-4B 将在需要时加载，空闲 10 分钟释放。" if local_runtime.installed()
                  else "未找到本机模型，请检查 .sku-model 或使用本地规则。", flush=True)
            if not args.no_browser:
                webbrowser.open(f"http://127.0.0.1:{server.server_port}/")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()

"""Manage only the CPU llama-server instance owned by this desktop session."""

from contextlib import contextmanager
import os
from pathlib import Path
import socket
import subprocess
import threading
import time

ROOT = Path(__file__).resolve().parent
MODEL_DIR = ROOT / ".sku-model"
RUNNER = MODEL_DIR / "runtime" / "llama-server.exe"
WEIGHTS = MODEL_DIR / "Qwen3-4B-Q4_K_M.gguf"
PORT = 18080
IDLE_SECONDS = 600
THREADS = max(1, min(6, (os.cpu_count() or 4) // 2))
managed = False
_process = None
_active = 0
_timer = None
_lock = threading.RLock()


def installed():
    return managed and RUNNER.is_file() and WEIGHTS.is_file()


def listening():
    with socket.socket() as sock:
        sock.settimeout(.15)
        return sock.connect_ex(("127.0.0.1", PORT)) == 0


def stop():
    global _process, _timer
    with _lock:
        if _timer:
            _timer.cancel()
            _timer = None
        if _process and _process.poll() is None:
            _process.terminate()
            _process.wait(timeout=10)
        _process = None


def _start(ready):
    global _process
    if listening():
        if ready():
            return
        raise RuntimeError("模型端口 18080 被其他服务占用，请检查或切换本地规则。")
    if _process and _process.poll() is None:
        raise RuntimeError("本机模型暂未响应，请稍后再试。")
    # The Windows runner treats command-line paths as ANSI. Pass only an ASCII
    # filename relative to its Unicode working directory, including on Chinese PCs.
    _process = subprocess.Popen([
        str(RUNNER), "-m", WEIGHTS.name, "--alias", "mini-mia-qwen3-4b",
        "--host", "127.0.0.1", "--port", str(PORT), "-ngl", "0",
        "-c", "6144", "-np", "2", "-b", "384", "-ub", "128",
        "-t", str(THREADS), "-tb", str(THREADS), "--poll", "0", "--poll-batch", "0",
        "--jinja", "--reasoning-budget", "0", "--no-webui", "--log-disable",
    ], cwd=MODEL_DIR, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
       stdin=subprocess.DEVNULL)
    deadline = time.monotonic() + 120
    while _process.poll() is None and time.monotonic() < deadline:
        if listening() and ready():
            return
        time.sleep(.25)
    stop()
    raise RuntimeError("无法启动 Qwen3-4B，请检查模型文件、可用内存及运行库。")


def _expire():
    with _lock:
        if _active == 0 and _timer is threading.current_thread():
            stop()


@contextmanager
def inference(ready):
    global _timer, _active
    if not installed():
        yield
        return
    with _lock:
        if _timer:
            _timer.cancel()
            _timer = None
        _start(ready)
        _active += 1
    try:
        yield
    finally:
        with _lock:
            _active -= 1
            if not _active and _process:
                _timer = threading.Timer(IDLE_SECONDS, _expire)
                _timer.daemon = True
                _timer.start()

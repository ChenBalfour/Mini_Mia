"""Build a Windows x64 desktop ZIP using the locked, tested Python 3.11 environment."""

import argparse
from hashlib import sha256
from importlib.metadata import distribution
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parent
FILES = """index.html styles.css workspace.js sku.js reimbursements.js
server.py local_runtime.py sku_model.py ocr_local.py receipt_model.py reimbursements.py
Start-MiniMia.ps1 LICENSE requirements-win311.lock""".split() + ["启动 Mini_Mia.cmd", "使用说明.txt"]
MODEL = ".sku-model/Qwen3-4B-Q4_K_M.gguf"
DIGEST = "7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5"


def sources():
    for name in FILES:
        yield ROOT / name, name
    for file in (ROOT / "licenses").glob("*.txt"):
        yield file, "licenses/" + file.name
    for file in (ROOT / ".sku-model/runtime").iterdir():
        if file.suffix == ".dll" or file.name.startswith("LICENSE") or file.name == "llama-server.exe":
            yield file, ".sku-model/runtime/" + file.name

    # Use only CPython's standard library and the files owned by locked wheels.
    base = Path(sys.base_prefix)
    for name in ("python.exe", "python311.dll", "python3.dll", "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt"):
        yield base / name, "runtime/" + name
    for file in (base / "DLLs").iterdir():
        if file.suffix in (".pyd", ".dll") and not file.name.startswith(("_test", "_ctypes_test", "_tkinter", "tcl", "tk8")):
            yield file, "runtime/DLLs/" + file.name
    for module in (base / "Lib").iterdir():
        if module.stem not in sys.stdlib_module_names or module.stem in ("tkinter", "idlelib", "turtledemo", "ensurepip"):
            continue
        files = module.rglob("*.py") if module.is_dir() else [module]
        for file in files:
            yield file, "runtime/" + file.relative_to(base).as_posix()
    for spec in (ROOT / "requirements-win311.lock").read_text().splitlines():
        if not spec:
            continue
        name, version = spec.split("==")
        dist = distribution(name)
        if dist.version != version:
            raise RuntimeError(f"Install {spec} before building")
        for item in dist.files:
            if ".." in item.parts or "__pycache__" in item.parts or item.is_absolute():
                continue
            if item.parts[0] == "onnxruntime" and len(item.parts) > 2 and item.parts[1] != "capi":
                continue
            if "tests" in item.parts or item.suffix in (".pyc", ".pyo"):
                continue
            yield Path(dist.locate_file(item)), "runtime/packages/" + item.as_posix()


def build(target):
    if sys.version_info[:2] != (3, 11) or sys.platform != "win32" or sys.maxsize < 2**32:
        raise RuntimeError("Run with the project Windows x64 Python 3.11 environment")
    prefix = "Mini_Mia/"
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as bundle:
        for file, name in sources():
            bundle.write(file, prefix + name)
        bundle.writestr(prefix + "runtime/python311._pth", ".\nDLLs\nLib\npackages\n..\n")
        digest = sha256()
        info = zipfile.ZipInfo(prefix + MODEL)
        info.file_size = (ROOT / MODEL).stat().st_size
        with (ROOT / MODEL).open("rb") as weights, bundle.open(info, "w", force_zip64=True) as output:
            while block := weights.read(4 * 1024**2):
                digest.update(block)
                output.write(block)
        if digest.hexdigest() != DIGEST:
            raise RuntimeError("Unexpected Qwen3-4B weights")
    temporary.replace(target)
    print(target, target.stat().st_size)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output)

"""构建 QuickNote 的 Windows 发布包（PyInstaller onedir + ZIP + SHA256）。

用法：
    python build_release.py             # 默认版本读 VERSION 文件
    python build_release.py 0.1.0
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import time
import zipfile

BASE = os.path.dirname(os.path.abspath(__file__))
NAME = "QuickNote"
DIST = os.path.join(BASE, "dist")
BUILD = os.path.join(BASE, "build")
RELEASE = os.path.join(BASE, "release")

HIDDEN = [
    "rapidocr_onnxruntime",
    "onnxruntime",
    "numpy",
    "PIL._tkinter_finder",
    "pystray._win32",
    "pynput.keyboard._win32",
    "pynput.mouse._win32",
    "win32clipboard",
    "win32com.client",
    "winsdk.windows.globalization",
    "winsdk.windows.graphics.imaging",
    "winsdk.windows.media.ocr",
    "winsdk.windows.storage.streams",
]

COLLECT_DATA = ["rapidocr_onnxruntime"]
COLLECT_BINARIES = ["onnxruntime"]


def run(cmd, **kw):
    print("+", " ".join(str(c) for c in cmd), flush=True)
    subprocess.check_call(cmd, **kw)


def version() -> str:
    if len(sys.argv) > 1:
        return sys.argv[1]
    path = os.path.join(BASE, "VERSION")
    if os.path.exists(path):
        return open(path, encoding="utf-8").read().strip()
    return "0.1.0"


def gate():
    print("== gate: selftest + --check ==", flush=True)
    run([sys.executable, os.path.join(BASE, "selftest.py"), "--headless"], cwd=BASE)
    run([sys.executable, os.path.join(BASE, "main.py"), "--check"], cwd=BASE)


def build():
    print("== pyinstaller ==", flush=True)
    shutil.rmtree(DIST, ignore_errors=True)
    shutil.rmtree(BUILD, ignore_errors=True)
    os.makedirs(DIST, exist_ok=True)

    args = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean",
        "--windowed",
        "--name", NAME,
        "--icon", os.path.join(BASE, "qn.ico"),
        "--distpath", DIST,
        "--workpath", BUILD,
        "--specpath", BUILD,
        "--add-data", f"{os.path.join(BASE, 'qn.ico')};.",
    ]
    for mod in HIDDEN:
        args += ["--hidden-import", mod]
    for pkg in COLLECT_DATA:
        args += ["--collect-data", pkg]
    for pkg in COLLECT_BINARIES:
        args += ["--collect-binaries", pkg]
    args.append(os.path.join(BASE, "main.py"))
    run(args, cwd=BASE)


def stage(ver: str) -> str:
    app = os.path.join(DIST, NAME)
    exe = os.path.join(app, f"{NAME}.exe")
    if not os.path.exists(exe):
        raise SystemExit(f"missing {exe}")

    stage_dir = os.path.join(RELEASE, f"{NAME}-{ver}-win64")
    shutil.rmtree(stage_dir, ignore_errors=True)
    shutil.copytree(app, stage_dir)
    for extra in ("README.md", "LICENSE", "启动.bat"):
        src = os.path.join(BASE, extra)
        if os.path.exists(src):
            shutil.copy2(src, stage_dir)

    readme = os.path.join(stage_dir, "使用说明.txt")
    with open(readme, "w", encoding="utf-8") as fh:
        fh.write(
            "随手笔记 QuickNote v%s\n"
            "=========================\n\n"
            "1. 把整个文件夹解压到任意位置（路径可以含中文和空格）。\n"
            "2. 双击 QuickNote.exe 启动，首次会要求选择保存目录。\n"
            "3. 选中文字按 Ctrl+Alt+Q 摘录；图片里的字按 Ctrl+Alt+A 框选。\n"
            "4. 笔记是保存目录里的「随手笔记-日期.md」，索引在 %%LOCALAPPDATA%%\\QuickNote。\n\n"
            "卸载：退出托盘程序后删除文件夹即可，笔记文件在你自己选的目录里。\n" % ver
        )

    zip_path = os.path.join(RELEASE, f"{NAME}-v{ver}-win64.zip")
    if os.path.exists(zip_path):
        os.remove(zip_path)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for root, _dirs, files in os.walk(stage_dir):
            for name in files:
                full = os.path.join(root, name)
                rel = os.path.relpath(full, stage_dir)
                zf.write(full, os.path.join(f"{NAME}-{ver}", rel))

    digest = sha256(zip_path)
    sums = os.path.join(RELEASE, "SHA256SUMS.txt")
    with open(sums, "w", encoding="utf-8", newline="\r\n") as fh:
        fh.write(f"{digest}  {os.path.basename(zip_path)}\r\n")
    print(f"zip      {zip_path}\nsha256   {digest}", flush=True)
    return zip_path


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ver = version()
    t0 = time.time()
    gate()
    build()
    zip_path = stage(ver)
    size = os.path.getsize(zip_path) / (1024 * 1024)
    print(f"done in {time.time() - t0:.0f}s, {size:.1f} MB", flush=True)


if __name__ == "__main__":
    main()

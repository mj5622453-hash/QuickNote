"""Windows 编辑框端到端回归；运行 python test_hotkey_editor.py。

使用独立测试编辑器、临时笔记目录和带标记的测试按键。
仅测试进程把这些标记按键视作物理输入；生产监听仍忽略注入事件。
验证真实 Win32 拦截、Ctrl+C、Markdown/SQLite 写入及普通 Q 输入。
在独立 Windows 测试会话中运行。摘录后核对剪贴板恢复，不写真实笔记。
"""
import json
import gc
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time


def run_editor(status_path):
    import tkinter as tk
    import win32api
    import win32gui

    root = tk.Tk()
    root.title("QuickNote 全局快捷键测试编辑器")
    root.geometry("480x160+240+240")
    root.attributes("-topmost", True)
    win32api.LoadKeyboardLayout("00000409", 1)
    text = tk.Text(root)
    text.pack(fill="both", expand=True)
    text.insert("1.0", "prefix TARGET suffix")
    text.tag_add("sel", "1.7", "1.13")
    text.mark_set("insert", "1.13")
    received = []
    copies = []

    def ctrl_q(event):
        received.append("Ctrl+Q")
        return "break"

    def ctrl_alt_q(event):
        received.append("Ctrl+Alt+Q")
        return "break"

    text.bind("<Control-Alt-q>", ctrl_alt_q)
    text.bind("<Control-Alt-Q>", ctrl_alt_q)
    text.bind("<Control-q>", ctrl_q)
    text.bind("<Control-Q>", ctrl_q)
    text.bind("<<Copy>>", lambda event: copies.append([str(i) for i in text.tag_ranges("sel")]))

    def publish():
        data = {"hwnd": win32gui.GetAncestor(root.winfo_id(), 2),
                "text": text.get("1.0", "end-1c"), "received": received,
                "selection": [str(i) for i in text.tag_ranges("sel")], "copies": copies}
        temp = status_path + ".tmp"
        Path(temp).write_text(json.dumps(data), encoding="utf-8")
        try:
            os.replace(temp, status_path)
        except PermissionError:
            pass  # Windows 不允许替换父进程此刻正在读取的文件；下轮重试。
        root.after(30, publish)

    def focus_editor():
        root.lift()
        root.focus_force()
        text.focus_force()
        text.tag_remove("sel", "1.0", "end")
        text.mark_set("insert", "1.13")

    root.after(100, focus_editor)
    root.after(150, publish)
    root.mainloop()


def run_test():
    from types import SimpleNamespace
    import win32api
    import capture
    import win32gui
    import win32process

    def wait_for(predicate, timeout=4):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            value = predicate()
            if value:
                return value
            time.sleep(0.03)
        raise AssertionError("Timed out waiting for test editor / capture")

    clipboard = capture.snapshot_clipboard()
    if clipboard is None or clipboard.formats is None:
        raise RuntimeError("Use a test desktop with an empty or plain-text clipboard.")

    child, listeners = None, ()
    with tempfile.TemporaryDirectory(prefix="qn_editor_") as temp_dir:
        os.environ["QUICKNOTE_HOME"] = os.path.join(temp_dir, "data")
        import hooks
        import storage

        storage.init_db()
        status_path = os.path.join(temp_dir, "editor.json")
        marker = 0x514E5453
        original_filter = hooks._win32_event_filter

        def test_filter(msg, data):
            if data.dwExtraInfo == marker:
                data = SimpleNamespace(vkCode=data.vkCode, flags=data.flags & ~0x12)
            return original_filter(msg, data)

        def status():
            try:
                return json.loads(Path(status_path).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return None

        def send(vk, up=False, extended=False):
            assert win32gui.GetForegroundWindow() == hwnd, "Test editor lost focus; no key sent"
            flags = (2 if up else 0) | (1 if extended else 0)
            win32api.keybd_event(vk, 0, flags, marker)
            time.sleep(0.04)

        try:
            child = subprocess.Popen([sys.executable, __file__, "--editor", status_path])
            editor = wait_for(status)
            hwnd = editor["hwnd"]
            if win32gui.GetForegroundWindow() != hwnd:
                attached = []
                current_thread = win32api.GetCurrentThreadId()
                foreground_thread = win32process.GetWindowThreadProcessId(win32gui.GetForegroundWindow())[0]
                target_thread = win32process.GetWindowThreadProcessId(hwnd)[0]
                try:
                    for target in set((foreground_thread, target_thread)) - {current_thread}:
                        win32process.AttachThreadInput(current_thread, target, True)
                        attached.append(target)
                    win32gui.SetForegroundWindow(hwnd)
                finally:
                    for target in reversed(attached):
                        win32process.AttachThreadInput(current_thread, target, False)
            wait_for(lambda: win32gui.GetForegroundWindow() == hwnd)
            hooks._win32_event_filter = test_filter
            notifications = []
            listeners = hooks.start_listeners(
                lambda kind, msg: notifications.append((kind, msg)),
                {"save_dir": os.path.join(temp_dir, "notes")})
            for listener in listeners:
                listener.wait()
            # 只用键盘建立选区；额外等待，覆盖旧版三秒窗口以外的操作。
            send(0xA0)  # Left Shift
            for _ in "TARGET":
                send(0x25, extended=True)  # Left arrow
                send(0x25, up=True, extended=True)
            send(0xA0, up=True)
            wait_for(lambda: status() and status()["selection"] == ["1.7", "1.13"])
            time.sleep(3.1)

            send(0xA2)  # Left Ctrl
            send(0xA4)  # Left Alt
            send(0x51)
            send(0x51)  # Q auto-repeat
            assert not storage.recent_notes(), "Capture must wait for release"
            send(0xA2, up=True)
            send(0xA4, up=True)
            send(0x51)  # Q is still held and this repeat must be suppressed
            send(0x51, up=True)
            rows = wait_for(storage.recent_notes)
            assert len(rows) == 1 and rows[0]["text"] == "TARGET", (rows, notifications)
            wait_for(lambda: hooks.state.state == "idle")
            editor = status()
            assert editor["text"] == "prefix TARGET suffix", editor
            assert editor["received"] == [], "Ctrl+Alt+Q reached the editor"
            assert "TARGET" in Path(rows[0]["file"]).read_text(encoding="utf-8")
            restored = capture.snapshot_clipboard()
            assert restored is not None and restored.formats == clipboard.formats
            print("PASS: Ctrl+Alt+Q saved a keyboard-only selection once after three seconds")

            send(0xA2)
            send(0x51)
            send(0x51, up=True)
            send(0xA2, up=True)
            wait_for(lambda: status() and status()["received"] == ["Ctrl+Q"])

            hooks.state.paused = True
            send(0xA2)
            send(0xA4)
            send(0x51)
            send(0x51, up=True)
            send(0xA4, up=True)
            send(0xA2, up=True)
            wait_for(lambda: status() and status()["received"] == ["Ctrl+Q", "Ctrl+Alt+Q"])
            assert len(storage.recent_notes()) == 1
            hooks.state.paused = False
            print("PASS: old Ctrl+Q and paused Ctrl+Alt+Q reach the active editor")

            send(0x51)
            send(0x51, up=True)
            editor = wait_for(lambda: status() if status() and status()["text"] != "prefix TARGET suffix" else None)
            assert editor["text"] == "prefix q suffix", editor
            assert len(storage.recent_notes()) == 1
            print("PASS: plain Q types normally and does not save a note")
            print("EDITABLE INPUT END-TO-END PASS")
        finally:
            hooks.stop_listeners(listeners)
            hooks._win32_event_filter = original_filter
            # 只释放本测试可能仍按下的按键。
            for vk in (0x25, 0x51, 0xA4, 0xA2, 0xA0):
                win32api.keybd_event(vk, 0, 3 if vk == 0x25 else 2, marker)
            if child is not None:
                child.terminate()
                child.wait(timeout=5)
            gc.collect()  # sqlite3 连接的循环引用在 Windows 删除临时目录前释放。


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--editor":
        run_editor(sys.argv[2])
    else:
        run_test()

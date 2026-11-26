"""QuickNote 随手笔记 — 入口。

用法：
    python main.py          打开笔记面板，并在托盘常驻
    python main.py --background  后台启动（开机自启使用）
    python main.py --check  组件自检（不启动监听/托盘，用于回归测试）
"""
import hashlib
import os
import queue
import sqlite3
import sys
import threading
import tkinter as tk

# storage 读取 QUICKNOTE_HOME 的时点早于 --check 入口。
if __name__ == "__main__" and "--check" in sys.argv:
    import atexit
    import tempfile

    check_home = tempfile.TemporaryDirectory(prefix="quicknote-check-")
    atexit.register(check_home.cleanup)
    os.environ["QUICKNOTE_HOME"] = check_home.name

import win32api
import win32event
import winerror

# 打包版是窗口程序：没有控制台时 stdout 为 None；重定向到文件时统一写 UTF-8，
# 免得 --check 的输出在 CI 或重定向场景下变成 GBK 乱码。
try:
    if sys.stdout is not None and hasattr(sys.stdout, "reconfigure") and not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError, OSError):
    pass

import config
import hooks
import ocr
import storage
import ui


def _release_instance(handles):
    for handle in handles or ():
        win32api.CloseHandle(handle)


def _claim_instance():
    """同一数据目录只启动一次，重复启动时唤起现有窗口。"""
    key = os.path.normcase(os.path.realpath(config.app_dir()))
    name = "Local\\QuickNote_" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
    event = win32event.CreateEvent(None, False, False, name + "_Open")
    try:
        mutex = win32event.CreateMutex(None, False, name + "_Instance")
    except Exception:
        win32api.CloseHandle(event)
        raise
    handles = (mutex, event)
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
        try:
            win32event.SetEvent(event)
        finally:
            _release_instance(handles)
        return None
    return handles


def _check_mode() -> int:
    """干跑所有组件，不弹窗常驻。"""
    storage.init_db()
    cfg = config.load_config()
    assert config.config_path()
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        n = storage.append_note("自检摘录文本", "TEST", "check", td)
        assert storage.count_today() == 1
        assert storage.get_note(n["id"])
        assert storage.search_notes("自检")
        assert storage.delete_note(n["id"])
        assert os.path.exists(td)
    hwnd = ui.make_icon_image()
    assert hwnd is not None

    # 图片取字：引擎可用时真识别一张小图，打包版也能在 --check 里验证 OCR 链路。
    if ocr.available():
        from PIL import Image as _Image, ImageDraw as _ImageDraw, ImageFont as _ImageFont

        sample = _Image.new("RGB", (520, 90), "white")
        draw = _ImageDraw.Draw(sample)
        try:
            font = _ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 34)
        except OSError:
            font = _ImageFont.load_default()
        draw.text((18, 24), "自检 OCR 2026", font=font, fill="black")
        recognized = ocr.recognize(sample)
        print(f"[check] ocr({ocr.engine_name()}) -> {recognized!r}")
        assert recognized.strip(), "OCR 返回空文本"
    else:
        print("[check] ocr unavailable")

    # UI 组件构造冒烟（构造后立即销毁）
    root = tk.Tk()
    root.withdraw()
    toast = ui.ToastManager(root)
    toast.show("info", "组件自检")
    panel = ui.NotesPanel(root, cfg)
    panel.win.update_idletasks()
    panel.win.destroy()
    root.destroy()
    print("[check] ui components OK")

    # 模拟快捷键触发后切到另一窗口，验证取消且不写入。
    notes = []
    hooks._cfg = cfg
    hooks._notify = lambda k, m: notes.append((k, m))
    hooks._do_trigger(-1)
    print(f"[check] trigger(switched-window) -> notify={notes}")
    assert notes and notes[0][0] == "warn", f"窗口切换应提示 warn，实际 {notes}"
    assert storage.count_today() == 0, "取消保存时不应写入"

    print("CHECK OK")
    return 0


def main() -> int:
    handles = _claim_instance()
    if handles is None:
        return 0
    root, tray, listeners = None, None, ()
    try:
        storage.init_db()
        cfg = config.load_config()

        root = tk.Tk()
        root.withdraw()
        root.title("QuickNote")
        actions = {}

        def poll_open_request():
            if win32event.WaitForSingleObject(handles[1], 0) == win32event.WAIT_OBJECT_0:
                if "open_panel" in actions:
                    actions["open_panel"]()
                else:
                    # The first-run wizard is still choosing a save folder.
                    for win in root.winfo_children():
                        if isinstance(win, tk.Toplevel):
                            win.deiconify()
                            win.lift()
                            win.focus_force()
            root.after(200, poll_open_request)

        root.after(200, poll_open_request)
        if not cfg.get("save_dir"):
            ui.SetupWizard(root, cfg)
            if not cfg.get("save_dir"):
                return 0  # 用户放弃

        toast = ui.ToastManager(root)

        def notify(kind, msg):
            toast.show(kind, msg)

        # 键盘钩子在自己的线程里跑，界面动作统一排到 Tk 主线程执行。
        ui_actions = queue.Queue()

        def run_ui_actions():
            while True:
                try:
                    action = ui_actions.get_nowait()
                except queue.Empty:
                    break
                try:
                    action()
                except Exception:
                    root.report_callback_exception(*sys.exc_info())
            root.after(60, run_ui_actions)

        def post(action):
            ui_actions.put(action)

        root.after(60, run_ui_actions)

        panel = {"win": None}

        def open_panel(note_id=None):
            w = panel["win"]
            if w is None or not w.win.winfo_exists():
                w = panel["win"] = ui.NotesPanel(
                    root, cfg, on_pause=toggle_pause, is_paused=lambda: hooks.state.paused,
                    notify=notify, on_saved=on_saved,
                )
            w.win.deiconify()
            w.win.lift()
            w.win.focus_force()
            if note_id is not None and not w.show_note(note_id):
                notify("warn", "这条摘录已不存在或暂时无法从索引读取")

        def refresh_panel():
            w = panel["win"]
            if w is not None and w.win.winfo_exists():
                w.refresh()

        def repair_notes(save_dir):
            try:
                recovered = storage.repair_index(save_dir)
            except (OSError, ValueError, sqlite3.Error):
                notify("warn", "搜索索引暂未完成检查，已保存的 Markdown 可在文件夹中查看")
                return
            if recovered:
                toast.show("info", f"已补建 {recovered} 条摘录的索引", on_display=refresh_panel)

        def on_saved(note):
            filename = os.path.basename(note["file"])
            note_id = note["id"]
            if note.get("index_pending"):
                toast.show("warn", f"正文已保存到 {filename}，正在尝试补建索引")
                threading.Thread(
                    target=repair_notes, args=(os.path.dirname(note["file"]),), daemon=True,
                ).start()
                return
            toast.show(
                "ok", f"已保存 · {filename}",
                action=lambda: open_panel(note_id), on_display=refresh_panel,
            )

        actions["open_panel"] = open_panel

        def open_image_capture(mode="region"):
            ui.start_image_capture(root, cfg, notify, on_saved, mode)

        def open_folder():
            try:
                os.startfile(cfg["save_dir"])
            except (OSError, KeyError):
                notify("warn", "无法打开保存文件夹，请在笔记面板重新选择")

        def toggle_pause():
            hooks.state.paused = not hooks.state.paused
            w = panel["win"]
            if w is not None and w.win.winfo_exists():
                w.update_status()
            notify("info", "监听已暂停" if hooks.state.paused else "监听已恢复")

        def toggle_autostart():
            if ui.set_autostart(not ui.is_autostart()):
                notify("info", "已开启开机自启" if ui.is_autostart()
                       else "已关闭开机自启")
            else:
                notify("warn", "设置开机自启失败")

        listeners = hooks.start_listeners(
            notify, cfg, on_saved=on_saved,
            on_image=lambda: post(lambda: open_image_capture("region")),
        )
        threading.Thread(target=repair_notes, args=(cfg["save_dir"],), daemon=True).start()

        tray = ui.build_tray(root, cfg, {
            "open_panel": open_panel,
            "open_folder": open_folder,
            "image": lambda: post(lambda: open_image_capture("region")),
            "has_ocr": ocr.available,
            "toggle_pause": toggle_pause,
            "toggle_autostart": toggle_autostart,
            "is_paused": lambda: hooks.state.paused,
            "is_autostart": ui.is_autostart,
            "quit": lambda: root.after(0, root.quit),
        })
        tray.run_detached()

        if "--background" not in sys.argv:
            root.after_idle(open_panel)
        notify("info", f"随手笔记已启动 · {hooks.CAPTURE_SHORTCUT} 摘录 · "
                       f"{hooks.IMAGE_SHORTCUT} 图片取字")
        root.mainloop()
        return 0
    finally:
        hooks.stop_listeners(listeners)
        if tray is not None:
            try:
                tray.stop()
            except Exception:
                pass
        if root is not None:
            try:
                root.destroy()
            except tk.TclError:
                pass
        _release_instance(handles)


if __name__ == "__main__":
    if "--check" in sys.argv:
        sys.exit(_check_mode())
    sys.exit(main())

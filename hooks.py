"""Windows 全局快捷键与摘录流程（pynput）。"""
import os
import threading
import time

from pynput import keyboard

import capture
import storage
from state import TriggerState

CAPTURE_SHORTCUT = "Ctrl+Alt+Q"
IMAGE_SHORTCUT = "Ctrl+Alt+A"
state = TriggerState()

_cfg = {}
_notify = lambda kind, msg: None  # noqa: E731
_on_saved = None
_on_image = None

_VK_Q = 0x51
_VK_A = 0x41
_VK_MENU, _VK_LMENU, _VK_RMENU = 0x12, 0xA4, 0xA5
_MOD_VKS = {
    0x11: "ctrl", 0xA2: "ctrl", 0xA3: "ctrl",
    _VK_MENU: "alt", _VK_LMENU: "alt", _VK_RMENU: "alt",
    0x10: "shift", 0xA0: "shift", 0xA1: "shift",
    0x5B: "cmd", 0x5C: "cmd",
}
_held_modifiers = set()
_keyboard_listener = None
_q_down = False
_q_suppressed = False
_a_down = False
_a_hotkey = False
_hotkey_released = threading.Event()
_hotkey_released.set()
_stopping = threading.Event()
_trigger_thread = None
# 自动化测试时允许处理注入的按键；日常运行保持关闭，避免模拟的 Ctrl+C 再次触发快捷键。
_ALLOW_INJECTED = os.environ.get("QUICKNOTE_ALLOW_INJECTED") == "1"


def _run_trigger_after_release(hwnd):
    """在物理快捷键松开后，向按下时的前台窗口发起摘录。"""
    try:
        while not _hotkey_released.wait(0.1):
            if _stopping.is_set() or state.paused:
                return
        if not _stopping.is_set() and not state.paused:
            # 最后一个物理 keyup 先离开低层钩子，再向前台发送 Ctrl+C。
            time.sleep(0.02)
            if not _stopping.is_set() and not state.paused:
                _do_trigger(hwnd)
    except Exception as error:
        _notify("warn", f"保存出错：{error}")
    finally:
        state.finish()


def _start_trigger_worker(hwnd):
    global _trigger_thread
    _trigger_thread = threading.Thread(target=_run_trigger_after_release, args=(hwnd,), daemon=True)
    _trigger_thread.start()


def _run_image_capture():
    try:
        _on_image()
    except Exception as error:
        _notify("warn", f"图片取字启动失败：{error}")


def _start_image_worker():
    threading.Thread(target=_run_image_capture, daemon=True).start()


def _win32_event_filter(msg, data):
    """拦截 Ctrl+Alt+Q（摘录）与 Ctrl+Alt+A（图片取字），放行其他输入。"""
    global _q_down, _q_suppressed, _a_down, _a_hotkey
    if data.flags & 0x12 and not _ALLOW_INJECTED:  # 忽略注入输入，包括本应用模拟的 Ctrl+C。
        return False
    down = msg in (0x0100, 0x0104)  # WM_KEYDOWN / WM_SYSKEYDOWN
    up = msg in (0x0101, 0x0105)
    if not (down or up):
        return False
    vk = data.vkCode
    if vk == _VK_MENU and data.flags & 0x01:  # 通用 Alt 虚拟键的右侧扩展标志。
        vk = _VK_RMENU
    if vk in _MOD_VKS:
        if down:
            _held_modifiers.add(vk)
        else:
            _held_modifiers.discard(vk)

    if vk == _VK_Q:
        repeated = _q_down
        _q_down = down
        if _q_suppressed:
            if up:
                _q_suppressed = False
                if not _held_modifiers:
                    _hotkey_released.set()
            # 同一个 Q 的连发和松开都吞掉，即使 Ctrl 或 Alt 已松开。
            _keyboard_listener.suppress_event()
            return False

    if vk == _VK_A:
        if up:
            _a_down = False
            _a_hotkey = False
            return False
        repeated = _a_down
        _a_down = True
        if _a_hotkey:
            # 同一次按下的连发全部吞掉，避免连续弹出识别窗口。
            _keyboard_listener.suppress_event()
            return False
        if repeated or _VK_RMENU in _held_modifiers or _on_image is None:
            return False
        if {_MOD_VKS[key] for key in _held_modifiers} != {"ctrl", "alt"}:
            return False
        if state.paused or _stopping.is_set():
            return False
        # 图片取字不等修饰键松开：遮罩一出来就是鼠标操作。
        # 注意 suppress_event() 靠抛异常标记吞键，必须在它之前把活儿派出去。
        _a_hotkey = True
        _start_image_worker()
        _keyboard_listener.suppress_event()
        return False

    if up:
        if not _q_suppressed and not _held_modifiers:
            _hotkey_released.set()
        return False
    if vk != _VK_Q or repeated or _VK_RMENU in _held_modifiers:
        return False  # 右 Alt（含 AltGr）留给输入法和键盘布局。
    if {_MOD_VKS[key] for key in _held_modifiers} != {"ctrl", "alt"}:
        return False

    if _hotkey_released.is_set():
        if state.paused or _stopping.is_set():
            return False
        hwnd = capture.get_foreground_hwnd()
        if not hwnd or capture.hwnd_pid(hwnd) == os.getpid():
            return False
        if state.begin():
            _hotkey_released.clear()
            _start_trigger_worker(hwnd)
    # 组合键尚未全部松开或当前任务仍在运行时，不再启动第二次摘录。
    _q_suppressed = True
    _keyboard_listener.suppress_event()
    # False 只跳过 pynput 的翻译/回调；不会阻止其他按键传给系统。
    return False


def _do_trigger(hwnd):
    if not hwnd or capture.get_foreground_hwnd() != hwnd:
        _notify("warn", "窗口已切换，已取消保存")
        return

    proc, title = capture.get_foreground_info(hwnd)

    # 在真正发起复制前拍快照，避免把用户稍早复制的新内容当成旧数据。
    snap = capture.snapshot_clipboard()
    if snap is None:
        _notify("warn", "暂时无法读取剪贴板，请重试摘录")
        return
    if snap.formats is None:
        _notify("warn", "剪贴板里有图片或文件。为保留原内容，本次摘录已取消")
        return

    if _stopping.is_set() or state.paused:
        return
    if capture.get_foreground_hwnd() != hwnd:
        _notify("warn", "窗口已切换，已取消保存")
        return
    if not capture.clipboard_unchanged(snap):
        _notify("warn", "剪贴板内容已变化，请重新摘录")
        return

    if _held_modifiers:
        _notify("warn", "请松开修饰键后重试摘录")
        return

    capture.send_ctrl_c()
    copied = capture.read_clipboard_after_copy(snap.sequence, hwnd)

    if _stopping.is_set() or state.paused:
        return
    if capture.get_foreground_hwnd() != hwnd:
        _notify("warn", "窗口已切换，已取消保存")
        return
    if copied is None:
        _notify("warn", "未捕获到选中文本")
        return

    # 复制结果仍归本次操作时才恢复，随后才进行磁盘写入。
    capture.restore_clipboard(snap, copied)
    try:
        note = storage.append_note(copied.text, proc, title, _cfg.get("save_dir", ""),
                                   max_len=int(_cfg.get("max_len", 5000)))
    except Exception as error:
        _notify("warn", f"保存失败：{error}")
        return

    if _on_saved is not None:
        try:
            _on_saved(note)
        except Exception:
            _notify("warn", "摘录已保存，界面更新失败")
        return
    if note.get("index_pending"):
        _notify("warn", "摘录已写入 Markdown，索引待恢复")
        return
    try:
        n = storage.count_today()
    except Exception:
        _notify("ok", "✓ 已存入随手笔记")
    else:
        _notify("ok", f"✓ 已存入随手笔记 · 今日第 {n} 条")


def start_listeners(notify, cfg, on_saved=None, on_image=None):
    """启动全局快捷键监听，返回可传给 stop_listeners 的监听器。"""
    global _cfg, _notify, _on_saved, _on_image, _keyboard_listener
    global _q_down, _q_suppressed, _a_down, _a_hotkey
    _cfg = cfg
    _notify = notify
    _on_saved = on_saved
    _on_image = on_image
    _held_modifiers.clear()
    _q_down = False
    _q_suppressed = False
    _a_down = False
    _a_hotkey = False
    _stopping.clear()
    _hotkey_released.set()
    listener = keyboard.Listener(win32_event_filter=_win32_event_filter)
    _keyboard_listener = listener
    listener.start()
    return (listener,)


def stop_listeners(listeners):
    _stopping.set()
    _hotkey_released.set()
    for l in listeners or []:
        try:
            l.stop()
        except Exception:
            pass
    if _trigger_thread is not None and _trigger_thread is not threading.current_thread():
        _trigger_thread.join(timeout=1)

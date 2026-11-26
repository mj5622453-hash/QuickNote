"""系统交互层：剪贴板、模拟 Ctrl+C、前台窗口信息（pywin32）。"""
import os
import time
from dataclasses import dataclass

import win32api
import win32clipboard
import win32con
import win32gui
import win32process

CF_UNICODETEXT = win32con.CF_UNICODETEXT
# 任何一次 OLE 复制（浏览器、Office、资源管理器）都会自动附加这两个记账格式，
# 它们不含用户内容，所以既不备份，也不该因此取消摘录。
_OLE_BOOKKEEPING = {"dataobject", "ole private data"}
# 数据是内核对象句柄而不是自包含字节的格式：读出的句柄无法写回原剪贴板。
_HANDLE_FORMATS = {
    win32con.CF_BITMAP, win32con.CF_METAFILEPICT,
    win32con.CF_PALETTE, win32con.CF_ENHMETAFILE,
}
_HANDLE_FORMAT_NAMES = {"bitmap", "metafilepict", "enhancedmetafile", "palette"}
_REGISTERED_FORMAT_START = 0xC000
_OPEN_RETRY = 3
_OPEN_DELAY = 0.05


@dataclass(frozen=True)
class ClipboardSnapshot:
    sequence: int
    # 空元组表示原剪贴板为空，None 表示无法可靠恢复全部格式。
    formats: tuple[tuple[int, str | bytes], ...] | None


@dataclass(frozen=True)
class ClipboardCopy:
    sequence: int
    text: str
    owner: int | None


def _open_clipboard(owner=None):
    """打开剪贴板，被占用时短暂重试。"""
    for attempt in range(_OPEN_RETRY):
        try:
            win32clipboard.OpenClipboard(owner)
            return True
        except win32clipboard.error:
            if attempt + 1 < _OPEN_RETRY:
                time.sleep(_OPEN_DELAY)
    return False


def _safe_close():
    try:
        win32clipboard.CloseClipboard()
    except win32clipboard.error:
        pass


def _read_open_text():
    if win32clipboard.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return win32clipboard.GetClipboardData(CF_UNICODETEXT)
    return None


def read_clipboard_text():
    """读取剪贴板纯文本；没有可用文本时返回 None。"""
    if not _open_clipboard():
        return None
    try:
        return _read_open_text()
    except win32clipboard.error:
        return None
    finally:
        _safe_close()


def _format_name(fmt):
    """返回注册格式的名称；标准格式没有名称。"""
    if fmt < _REGISTERED_FORMAT_START:
        return ""
    try:
        return win32clipboard.GetClipboardFormatName(fmt) or ""
    except (AttributeError, TypeError, win32clipboard.error):
        return ""


def _is_ole_bookkeeping(name):
    """Windows 自己附加的 OLE 记账格式，跳过它不影响用户内容。"""
    return name.casefold() in _OLE_BOOKKEEPING


def _needs_handle(fmt, name):
    """该格式只能连同内核句柄一起存在于原剪贴板，无法备份。"""
    return fmt in _HANDLE_FORMATS or name.casefold() in _HANDLE_FORMAT_NAMES


def snapshot_clipboard() -> ClipboardSnapshot | None:
    """记录序列号，并备份所有能原样写回的剪贴板格式。

    先只枚举分类、不读取数据，避免为注定放弃的格式触发延迟渲染。除 OLE 记账格式
    外，凡是能读成 str/bytes 的格式都一并保存，包括 HTML Format、Rich Text Format
    和 CF_DIB 这类自包含数据；摘录结束后再原样写回。
    """
    if not _open_clipboard():
        return None
    try:
        formats = []
        fmt = 0
        while fmt := win32clipboard.EnumClipboardFormats(fmt):
            name = _format_name(fmt)
            if _is_ole_bookkeeping(name):
                continue
            if _needs_handle(fmt, name):
                return ClipboardSnapshot(win32clipboard.GetClipboardSequenceNumber(), None)
            formats.append(fmt)
        values = tuple((fmt, win32clipboard.GetClipboardData(fmt)) for fmt in formats)
        sequence = win32clipboard.GetClipboardSequenceNumber()
        if any(not isinstance(data, (str, bytes)) for _, data in values):
            return ClipboardSnapshot(sequence, None)
        return ClipboardSnapshot(sequence, values)
    except (AttributeError, win32clipboard.error, TypeError):
        return None
    finally:
        _safe_close()


def clipboard_unchanged(snapshot: ClipboardSnapshot) -> bool:
    """向前台发送 Ctrl+C 前，再检查一次剪贴板序列号。"""
    return win32clipboard.GetClipboardSequenceNumber() == snapshot.sequence


def _clipboard_owner():
    try:
        return win32clipboard.GetClipboardOwner()
    except win32clipboard.error as error:
        # 0 表示剪贴板没有归属窗口；1400 表示归属窗口已被销毁，
        # 例如临时窗口关闭或写入方进程退出，两种情况都当作没有属主。
        if error.winerror in (0, 1400):
            return None
        raise


def _replace_clipboard(formats, copy: ClipboardCopy | None = None) -> bool:
    # 以 NULL 属主打开剪贴板：EmptyClipboard 会把归属交给当前任务，
    # 不必创建临时窗口，也不会在窗口销毁后留下失效的属主句柄。
    if not _open_clipboard():
        return False
    try:
        if copy is not None and (
            win32clipboard.GetClipboardSequenceNumber() != copy.sequence
            or _clipboard_owner() != copy.owner
        ):
            return False
        win32clipboard.EmptyClipboard()
        restored = True
        for fmt, data in formats:
            try:
                win32clipboard.SetClipboardData(fmt, data)
            except (TypeError, win32clipboard.error):
                # 个别格式写不回去时仍尽量保住其余格式，尤其是文本。
                restored = False
        return restored
    except win32clipboard.error:
        return False
    finally:
        _safe_close()


def restore_clipboard(snapshot: ClipboardSnapshot, copy: ClipboardCopy) -> bool:
    """仅在剪贴板仍是本次复制结果时恢复，包括原来为空的状态。"""
    return snapshot.formats is not None and _replace_clipboard(snapshot.formats, copy)


def write_clipboard_text(text: str) -> bool:
    return _replace_clipboard(((CF_UNICODETEXT, text),))


def clear_clipboard() -> None:
    _replace_clipboard(())


def send_ctrl_c() -> None:
    """向当前前台窗口模拟 Ctrl+C（keybd_event）。"""
    VK_C = 0x43
    win32api.keybd_event(win32con.VK_CONTROL, 0, 0, 0)
    try:
        win32api.keybd_event(VK_C, 0, 0, 0)
        try:
            time.sleep(0.03)
        finally:
            win32api.keybd_event(VK_C, 0, win32con.KEYEVENTF_KEYUP, 0)
    finally:
        win32api.keybd_event(win32con.VK_CONTROL, 0, win32con.KEYEVENTF_KEYUP, 0)


def read_clipboard_after_copy(previous_sequence: int, expected_hwnd: int,
                              retries: int = 3, delay: float = 0.12) -> ClipboardCopy | None:
    """等待目标窗口引发剪贴板更新，并将文本和新序列号一起读出。"""
    expected_pid = hwnd_pid(expected_hwnd)
    for _ in range(retries):
        time.sleep(delay)
        if get_foreground_hwnd() != expected_hwnd:
            return None
        if not _open_clipboard():
            continue
        try:
            sequence = win32clipboard.GetClipboardSequenceNumber()
            owner = _clipboard_owner()
            owner_pid = hwnd_pid(owner) if owner else -1
            owned_by_target = owner == expected_hwnd or (expected_pid > 0 and owner_pid == expected_pid)
            if not owned_by_target and expected_pid > 0 and owner_pid > 0:
                if sequence != previous_sequence:
                    return None  # 另一应用刚刚写入，停止捕获。
                continue
            # 目标窗口可能使用延迟渲染，读取文本本身才会推进序列号。
            if sequence == previous_sequence and not owned_by_target:
                continue
            text = _read_open_text()
            sequence = win32clipboard.GetClipboardSequenceNumber()
            if sequence != previous_sequence and isinstance(text, str) and text.strip():
                return ClipboardCopy(sequence, text, owner)
        except (win32clipboard.error, TypeError):
            continue
        finally:
            _safe_close()
    return None


# ---------- 前台窗口 ----------

_FRIENDLY = {
    "MSEDGE.EXE": "Edge", "CHROME.EXE": "Chrome", "FIREFOX.EXE": "Firefox",
    "WINWORD.EXE": "Word", "EXCEL.EXE": "Excel", "POWERPNT.EXE": "PPT",
    "OBSIDIAN.EXE": "Obsidian", "ACROBAT.EXE": "Acrobat",
    "ACROBAT64.EXE": "Acrobat", "CAJVIEWER.EXE": "CAJViewer",
    "SUMOTRAPDF.EXE": "SumatraPDF", "ZOTERO.EXE": "Zotero",
    "NOTEPAD.EXE": "记事本", "EXPLORER.EXE": "资源管理器",
}


def friendly_proc(proc_name: str) -> str:
    return _FRIENDLY.get((proc_name or "").upper(), (proc_name or "").rsplit(".", 1)[0])


def get_foreground_hwnd():
    try:
        return win32gui.GetForegroundWindow()
    except Exception:
        return None


def hwnd_pid(hwnd) -> int:
    try:
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        return pid
    except Exception:
        return -1


def get_foreground_info(hwnd=None):
    """返回指定或当前前台窗口的 (友好进程名, 窗口标题)。"""
    if hwnd is None:
        hwnd = get_foreground_hwnd()
    if not hwnd:
        return "", ""
    try:
        title = win32gui.GetWindowText(hwnd)
    except Exception:
        title = ""
    proc = ""
    try:
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        h = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        try:
            proc = os.path.basename(win32process.GetModuleFileNameEx(h, 0))
        finally:
            win32api.CloseHandle(h)
    except Exception:
        pass
    return friendly_proc(proc), title

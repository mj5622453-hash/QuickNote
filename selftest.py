"""QuickNote 模块级冒烟测试。

覆盖：状态机、md/SQLite、剪贴板，以及首次向导、窗口显示和单实例唤醒。
剪贴板及 Ctrl+C 模拟使用替身，测试不影响系统剪贴板。

运行：python selftest.py
"""
import os
import sys
import tempfile
from datetime import datetime

os.environ.setdefault("QUICKNOTE_HOME", tempfile.mkdtemp(prefix="qn_selftest_"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import capture  # noqa: E402
import config  # noqa: E402
import storage  # noqa: E402
from state import BUSY, IDLE, TriggerState  # noqa: E402

FAILED = []
CHECK_COUNT = 0


def check(name, cond):
    global CHECK_COUNT
    CHECK_COUNT += 1
    status = "PASS" if cond else "FAIL"
    print(f"[{status}] {name}")
    if not cond:
        FAILED.append(name)


# ---------- 状态机 ----------

def test_state():
    s = TriggerState()
    check("state: 初始 idle", s.state == IDLE)
    check("state: 空闲时可直接启动摘录", s.begin() and s.state == BUSY)
    check("state: busy 时不重复启动", not s.begin())
    s.paused = True
    s.finish()
    check("state: finish 回 idle 且保留暂停", s.state == IDLE and s.paused)
    check("state: 暂停期间不开始摘录", not s.begin())
    s.paused = False
    check("state: 恢复后可直接摘录", s.begin())


# ---------- 热键回归（直接喂事件和 mock，不发送系统按键或访问剪贴板） ----------

def test_hotkey():
    import threading
    from contextlib import ExitStack
    from types import SimpleNamespace
    from unittest.mock import Mock, patch

    import hooks

    class Suppressed(Exception):
        """替代 pynput 在同步钩子内用于吞键的异常。"""

    with ExitStack() as stack:
        listener = Mock()
        listener.suppress_event.side_effect = Suppressed
        worker = Mock()
        released = threading.Event()
        stopping = threading.Event()
        for name, value in {
            "state": TriggerState(), "_held_modifiers": set(), "_keyboard_listener": listener,
            "_q_down": False, "_q_suppressed": False, "_hotkey_released": released,
            "_stopping": stopping, "_start_trigger_worker": worker, "_notify": Mock(),
        }.items():
            stack.enter_context(patch.object(hooks, name, value))
        foreground = stack.enter_context(patch.object(capture, "get_foreground_hwnd", return_value=22))
        pid = stack.enter_context(patch.object(capture, "hwnd_pid", return_value=os.getpid() + 1))

        def reset(paused=False):
            hooks.state = TriggerState()
            hooks.state.paused = paused
            hooks._held_modifiers.clear()
            hooks._q_down = False
            hooks._q_suppressed = False
            released.set()
            stopping.clear()
            listener.reset_mock()
            worker.reset_mock()
            foreground.reset_mock(return_value=True)
            foreground.return_value = 22
            pid.return_value = os.getpid() + 1

        def emit(vk, down=True, flags=0, system=False):
            msg = (0x0104 if down else 0x0105) if system else (0x0100 if down else 0x0101)
            try:
                result = hooks._win32_event_filter(
                    msg, SimpleNamespace(vkCode=vk, flags=flags))
            except Suppressed:
                return True
            assert result is False, "未吞键时跳过 pynput 翻译，继续交给系统"
            return False

        def press_modifiers(ctrl=0xA2, alt=0xA4):
            return not emit(ctrl) and not emit(alt, system=True)

        for ctrl in (0xA2, 0xA3):
            reset()
            check(f"hotkey: Ctrl {ctrl} 与左 Alt 自身放行", press_modifiers(ctrl))
            check(f"hotkey: 无需鼠标或计时即可拦截 Ctrl {ctrl}+Alt+Q",
                  emit(0x51, system=True))
            check("hotkey: 在 Q 按下时同步获取前台窗口",
                  foreground.call_count == 1 and worker.call_args.args == (22,))
            foreground.return_value = 55
            check("hotkey: 长按 Q 不建立第二个任务",
                  emit(0x51, system=True) and worker.call_count == 1 and hooks.state.state == BUSY)
            check("hotkey: Ctrl 先松也等待其余快捷键",
                  not emit(ctrl, down=False) and not released.is_set())
            check("hotkey: Q 松开且 Alt 未松开时仍不复制",
                  emit(0x51, down=False, system=True) and not released.is_set())
            check("hotkey: 最后松 Alt 后准许复制",
                  not emit(0xA4, down=False, system=True) and released.is_set())
            check("hotkey: 窗口切换后仍保留按下时的窗口句柄",
                  foreground.call_count == 1 and worker.call_args.args == (22,))

        reset()
        press_modifiers()
        emit(0x51)
        emit(0xA2, down=False)
        emit(0xA4, down=False)
        check("hotkey: Ctrl 和 Alt 先松时吞 Q 连发及松开",
              emit(0x51) and not released.is_set() and emit(0x51, down=False)
              and released.is_set())
        check("hotkey: 暂存处理中忽略新快捷键任务",
              press_modifiers() and emit(0x51) and emit(0x51, down=False)
              and worker.call_count == 1)
        emit(0xA4, down=False)
        emit(0xA2, down=False)
        hooks.state.finish()
        check("hotkey: 上一个任务完成后可重新触发",
              press_modifiers() and emit(0x51) and worker.call_count == 2)

        reset()
        press_modifiers()
        emit(0x51)
        emit(0x51, down=False)
        hooks.state.paused = True
        hooks.state.finish()
        check("hotkey: 暂停取消后组合键仍按住时 Q 重按沿用拦截",
              emit(0x51) and emit(0x51, down=False) and worker.call_count == 1)
        emit(0xA2, down=False)
        emit(0xA4, down=False)
        check("hotkey: 完整松开后暂停期间的下一组按键正常放行",
              press_modifiers() and not emit(0x51) and not emit(0x51, down=False)
              and worker.call_count == 1)

        for label, keys in (
            ("普通 Q", ()), ("旧 Ctrl+Q", (0xA2,)), ("Alt+Q", (0xA4,)),
            ("多按 Shift", (0xA2, 0xA4, 0xA0)), ("多按 Win", (0xA2, 0xA4, 0x5B)),
            ("AltGr 伴随 Ctrl", (0xA2, 0xA5)),
        ):
            reset()
            for key in keys:
                emit(key)
            check(f"hotkey: {label} 正常放行",
                  not emit(0x51) and not emit(0x51, down=False) and not worker.called)

        reset()
        emit(0xA2)
        emit(0x12, flags=0x01, system=True)
        check("hotkey: 扩展 Alt 虚拟键识别成右 Alt",
              not emit(0x51) and not emit(0x51, down=False) and not worker.called)

        reset()
        emit(0x51)
        press_modifiers()
        check("hotkey: 先按住普通 Q 再按 Ctrl+Alt 不截获连发",
              not emit(0x51) and not emit(0x51, down=False) and not worker.called)

        for label, hwnd, same_process, paused in (
            ("前台无窗口", None, False, False), ("应用自身前台", 22, True, False),
            ("暂停", 22, False, True),
        ):
            reset(paused=paused)
            foreground.return_value = hwnd
            if same_process:
                pid.return_value = os.getpid()
            check(f"hotkey: {label}时组合键放行",
                  press_modifiers() and not emit(0x51) and not emit(0x51, down=False)
                  and not worker.called)

        for flags in (0x02, 0x10, 0x12):
            reset()
            press_modifiers()
            passed = all(not emit(vk, down=down, flags=flags)
                         for vk, down in ((0x11, True), (0x43, True), (0x51, True),
                                          (0xA2, False), (0xA4, False)))
            check(f"hotkey: 注入标记 {flags} 不改变物理状态或开启任务",
                  passed and hooks._held_modifiers == {0xA2, 0xA4} and not worker.called)

        reset()
        press_modifiers()
        emit(0x51)
        emit(0xA0)
        emit(0x51, down=False)
        emit(0xA2, down=False)
        emit(0xA4, down=False)
        check("hotkey: 要等到新增修饰键松开后才复制", not released.is_set())
        emit(0xA0, down=False)
        check("hotkey: 新增修饰键松开后准许复制", released.is_set())

        for cancellation in (None, "停止", "暂停"):
            reset()
            hooks.state.begin()
            released.clear()
            copied = threading.Event()
            with patch.object(hooks, "_do_trigger", side_effect=lambda hwnd: copied.set()) as copy:
                thread = threading.Thread(target=hooks._run_trigger_after_release, args=(22,))
                thread.start()
                try:
                    check("worker: 快捷键未全松开时阻止提前复制",
                          not copied.wait(0.12) and hooks.state.state == BUSY)
                    if cancellation == "停止":
                        stopping.set()
                    elif cancellation == "暂停":
                        hooks.state.paused = True
                    else:
                        released.set()
                    thread.join(1)
                    if cancellation:
                        check(f"worker: {cancellation}取消复制并恢复空闲",
                              not thread.is_alive() and not copy.called and hooks.state.state == IDLE)
                    else:
                        check("worker: 保存任务使用按下时的窗口并恢复空闲",
                              not thread.is_alive() and copy.call_args.args == (22,)
                              and hooks.state.state == IDLE)
                finally:
                    stopping.set()
                    released.set()
                    thread.join(1)

        for cancellation in ("停止", "暂停"):
            reset()
            hooks.state.begin()

            def cancel_during_settle(_seconds):
                if cancellation == "停止":
                    stopping.set()
                else:
                    hooks.state.paused = True

            with patch.object(hooks.time, "sleep", side_effect=cancel_during_settle), \
                    patch.object(hooks, "_do_trigger") as copy:
                hooks._run_trigger_after_release(22)
                check(f"worker: 组合键松开让路期间{cancellation}可取消复制",
                      not copy.called and hooks.state.state == IDLE)


# ---------- storage ----------

def test_storage():
    storage.init_db()
    tmp = tempfile.mkdtemp(prefix="qn_md_")
    d1 = datetime(2026, 10, 14, 14, 0, 0)
    d2 = datetime(2026, 10, 14, 14, 5, 0)
    d3 = datetime(2026, 10, 14, 14, 30, 0)

    n1 = storage.append_note("第一条摘录", "WINWORD", "实验记录.docx", tmp, dt=d1)
    n2 = storage.append_note("第二条摘录", "msedge", "文献页标题", tmp, dt=d2)
    n3 = storage.append_note("多行摘录\n第二行 # 小标题\n> 嵌套引用",
                             "TEST", "t3", tmp, dt=d3)

    path = storage.md_path_for(tmp, "2026-10-14")
    check("storage: md 文件已创建", os.path.exists(path))
    with open(path, encoding="utf-8") as f:
        content = f.read()
    check("storage: 文件标题", content.startswith("# 随手笔记 · 2026-10-14"))
    check("storage: 含第一条", "第一条摘录" in content)
    check("storage: 含第二条", "第二条摘录" in content)
    check("storage: 含多行摘录", "多行摘录" in content)
    check("storage: 来源标注", "14:05 · msedge · 文献页标题" in content)
    check("storage: 倒序插入（最新在上）",
          content.index("14:30") < content.index("14:05") < content.index("14:00"))
    check("storage: 引用块格式", "> 第二行 # 小标题" in content)

    check("storage: count_today", storage.count_today(datetime(2026, 10, 14, 23, 0)) == 3)
    check("storage: search 命中", len(storage.search_notes("第二条")) == 1)
    check("storage: search 空关键词回退最近", len(storage.search_notes("")) == 3)
    check("storage: get_note", storage.get_note(n2["id"])["title"] == "文献页标题")
    check("storage: 长度截断",
          len(storage.append_note("x" * 6000, "TEST", "long", tmp,
                                  max_len=100, dt=d3)["text"]) <= 110)

    storage.delete_note(n3["id"])
    with open(path, encoding="utf-8") as f:
        content2 = f.read()
    check("storage: 删除后 md 无该段", "多行摘录" not in content2)
    check("storage: 删除后其他段保留",
          "第一条摘录" in content2 and "第二条摘录" in content2)
    check("storage: 删除后 count", storage.count_today(datetime(2026, 10, 14, 23, 0)) == 3)

    # 空文本保护
    try:
        storage.append_note("   ", "TEST", "empty", tmp, dt=d1)
        check("storage: 空文本拒绝", False)
    except ValueError:
        check("storage: 空文本拒绝", True)

    # 删除不存在的条目
    check("storage: 删除不存在条目返回 False",
          storage.delete_note(99999) is False)


def test_storage_recovery():
    import sqlite3
    from contextlib import closing
    from pathlib import Path
    from unittest.mock import patch

    dt = datetime(2026, 10, 15, 14, 5)
    with tempfile.TemporaryDirectory(prefix="qn_recovery_") as tmp, \
            patch.object(storage, "DB_PATH", os.path.join(tmp, "notes.db")):
        storage.init_db()
        with patch.object(storage, "_index_note", side_effect=sqlite3.OperationalError("test")):
            pending = storage.append_note("索引待恢复", "TEST", "重建测试", tmp, dt=dt)
        check("storage: 索引失败时返回待恢复状态", pending["index_pending"] and pending["id"] is None)
        check("storage: 索引失败时保留 Markdown 正文",
              "索引待恢复" in Path(pending["file"]).read_text(encoding="utf-8"))
        check("storage: 重建索引找到未登记的笔记", storage.repair_index(tmp) == 1)
        check("storage: 重建索引重复运行不增加记录",
              storage.repair_index(tmp) == 0 and len(storage.search_notes("索引待恢复")) == 1)

        first = storage.append_note("相同摘录", "TEST", "同分钟", tmp, dt=dt)
        last = storage.append_note("相同摘录", "TEST", "同分钟", tmp, dt=dt)
        check("storage: 同分钟同文可按标识删除单条笔记", storage.delete_note(first["id"]))
        document = Path(last["file"]).read_text(encoding="utf-8")
        check("storage: 精确删除保留另一条笔记",
              first["note_uid"] not in document and last["note_uid"] in document)

        old_md = Path(storage.md_path_for(tmp, "2026-10-16"))
        old_md.write_text("## 14:05 · TEST · 旧内容\n> 无法区分的旧摘录\n", encoding="utf-8")
        old_bytes = old_md.read_bytes()
        with closing(sqlite3.connect(storage.DB_PATH)) as c, c:
            c.executemany("INSERT INTO notes(ts, text, proc, title, file) VALUES(?,?,?,?,?)", [
                (f"2026-10-16 14:05:0{sec}", "无法区分的旧摘录", "TEST", "旧内容", str(old_md))
                for sec in range(2)
            ])
        old_rows = storage.search_notes("无法区分的旧摘录")
        check("storage: 多条旧索引指向同一段落时保留资料",
              not storage.delete_note(old_rows[0]["id"]) and old_md.read_bytes() == old_bytes
              and len(storage.search_notes("无法区分的旧摘录")) == 2)


# ---------- capture（接口替身，不访问系统剪贴板） ----------

def test_capture():
    from unittest.mock import patch

    class FakeClipboard:
        class error(Exception):
            winerror = 0

        def __init__(self):
            self.entries = {}
            self.owner = None
            self.sequence = 0
            self.opened = False
            self.writes = 0
            self.reads = []
            self.on_read = None
            self.names = {}

        def replace(self, entries, owner):
            assert not self.opened
            self.entries = dict(entries)
            self.owner = owner
            self.sequence += 1

        def OpenClipboard(self, owner=None):
            assert not self.opened
            self.opened = True
            self.next_owner = owner

        def CloseClipboard(self):
            assert self.opened
            self.opened = False

        def EnumClipboardFormats(self, fmt):
            assert self.opened
            formats = [0, *self.entries, 0]
            return formats[formats.index(fmt) + 1]

        def IsClipboardFormatAvailable(self, fmt):
            assert self.opened
            return fmt in self.entries

        def GetClipboardData(self, fmt):
            assert self.opened
            self.reads.append(fmt)
            if self.on_read:
                self.on_read()
            return self.entries[fmt]

        def GetClipboardSequenceNumber(self):
            return self.sequence

        def GetClipboardFormatName(self, fmt):
            assert self.opened
            return self.names.get(fmt, "")

        def GetClipboardOwner(self):
            assert self.opened
            if self.owner is None:
                raise self.error()
            return self.owner

        def EmptyClipboard(self):
            assert self.opened
            self.entries.clear()
            self.owner = self.next_owner
            self.sequence += 1
            self.writes += 1

        def SetClipboardData(self, fmt, value):
            assert self.opened and self.owner == self.next_owner
            self.entries[fmt] = value

    fake = FakeClipboard()
    plain = capture.CF_UNICODETEXT
    ansi = capture.win32con.CF_TEXT
    with patch.object(capture, "win32clipboard", fake), \
            patch.object(capture.win32gui, "CreateWindowEx", return_value=99), \
            patch.object(capture.win32gui, "DestroyWindow"), \
            patch.object(capture, "get_foreground_hwnd", return_value=22), \
            patch.object(capture, "hwnd_pid", side_effect={22: 2, 23: 2, 31: 3}.get), \
            patch.object(capture.time, "sleep"):
        check("capture: 显式复制命令仍写入 Unicode",
              capture.write_clipboard_text("qn-selftest-✓") and
              capture.read_clipboard_text() == "qn-selftest-✓")

        original = {plain: "同文", ansi: b"original-ansi"}
        fake.replace(original, owner=23)
        snapshot = capture.snapshot_clipboard()
        check("capture: 旧文本不变时不可误判为新复制",
              capture.read_clipboard_after_copy(snapshot.sequence, 22) is None)

        fake.replace({plain: "同文"}, owner=23)
        copied = capture.read_clipboard_after_copy(snapshot.sequence, 22)
        check("capture: 序列号变化时相同文本也是新复制",
              copied is not None and copied.text == "同文" and copied.owner == 23)
        check("capture: 恢复原有纯文本的全部标准格式",
              capture.restore_clipboard(snapshot, copied) and fake.entries == original)

        fake.replace({}, owner=None)
        snapshot = capture.snapshot_clipboard()
        fake.replace({plain: "new"}, owner=23)
        copied = capture.read_clipboard_after_copy(snapshot.sequence, 22)
        check("capture: 正常摘录后恢复空剪贴板",
              copied is not None and capture.restore_clipboard(snapshot, copied) and not fake.entries)

        fake.replace({plain: "original"}, owner=23)
        snapshot = capture.snapshot_clipboard()
        fake.replace({plain: "copy"}, owner=23)
        copied = capture.read_clipboard_after_copy(snapshot.sequence, 22)
        restore_open = fake.OpenClipboard

        def replace_before_open(owner):
            fake.replace({plain: "用户新复制"}, owner=31)
            restore_open(owner)

        with patch.object(fake, "OpenClipboard", side_effect=replace_before_open):
            check("capture: 获取恢复锁前的新内容不会被覆盖",
                  not capture.restore_clipboard(snapshot, copied) and
                  fake.entries == {plain: "用户新复制"})

        check("capture: 已知由其他应用复制的新内容不会被保存",
              capture.read_clipboard_after_copy(copied.sequence, 22) is None)

        fake.replace({plain: "delayed"}, owner=23)
        before_render = fake.sequence

        def render_delayed_text():
            fake.sequence += 1
            fake.on_read = None

        fake.on_read = render_delayed_text
        delayed = capture.read_clipboard_after_copy(before_render, 22)
        check("capture: 延迟渲染增加序列号后接收文本",
              delayed is not None and delayed.sequence == before_render + 1
              and delayed.text == "delayed")

        # OLE 复制总会附加 DataObject / Ole Private Data，不能因此取消摘录。
        ole, html, rtf = 0xC009, 0xC001, 0xC002
        fake.names = {ole: "DataObject", 0xC013: "Ole Private Data",
                      html: "HTML Format", rtf: "Rich Text Format"}
        fake.replace({plain: "原文本", ole: b"dataobject", 0xC013: b"ole"}, owner=31)
        snapshot = capture.snapshot_clipboard()
        check("capture: OLE 记账格式不阻止摘录也不进备份",
              snapshot is not None and snapshot.formats == ((plain, "原文本"),))

        rich = {plain: "原文本", capture.win32con.CF_DIB: b"dib",
                html: b"<html>rich</html>", rtf: b"{\\rtf1 rich}"}
        fake.replace({**rich, ole: b"dataobject", 0xC013: b"ole"}, owner=31)
        snapshot = capture.snapshot_clipboard()
        check("capture: 富文本与位图字节一并备份",
              snapshot is not None and
              snapshot.formats == ((plain, "原文本"), (capture.win32con.CF_DIB, b"dib"),
                                   (html, b"<html>rich</html>"), (rtf, b"{\\rtf1 rich}")))
        fake.replace({plain: "摘录结果"}, owner=23)
        copied = capture.read_clipboard_after_copy(snapshot.sequence, 22)
        check("capture: 富文本与位图字节原样恢复",
              capture.restore_clipboard(snapshot, copied) and fake.entries == rich)

        fake.replace({plain: "原文本", capture.win32con.CF_BITMAP: 42}, owner=31)
        fake.reads.clear()
        snapshot = capture.snapshot_clipboard()
        check("capture: 位图句柄格式放弃备份且不触发读取",
              snapshot is not None and snapshot.formats is None and not fake.reads)

        fake.replace({plain: "原文本", capture.win32con.CF_HDROP: ("a.py",)}, owner=31)
        snapshot = capture.snapshot_clipboard()
        check("capture: 文件列表无法读成字节时放弃备份",
              snapshot is not None and snapshot.formats is None)

        with patch.object(fake, "OpenClipboard", side_effect=fake.error):
            check("capture: 剪贴板占用时放弃快照", capture.snapshot_clipboard() is None)

    check("capture: 进程友好名", capture.friendly_proc("MSEDGE.EXE") == "Edge")
    check("capture: 未知进程原名", capture.friendly_proc("foo.exe") == "foo")
    check("capture: 图标生成", ui_make_icon())


def test_capture_flow():
    import threading
    from contextlib import ExitStack
    from unittest.mock import Mock, patch

    import hooks

    state = TriggerState()
    state.begin()
    snapshot = capture.ClipboardSnapshot(12, ((capture.CF_UNICODETEXT, "原文本"),))
    copied = capture.ClipboardCopy(14, "摘录", 23)
    row = {"id": 9, "index_pending": False}
    with ExitStack() as stack:
        for name, value in {"state": state, "_stopping": threading.Event(),
                            "_cfg": {"save_dir": "sample-path"}, "_on_saved": Mock(),
                            "_held_modifiers": set(),
                            "_notify": Mock()}.items():
            stack.enter_context(patch.object(hooks, name, value))
        foreground = stack.enter_context(patch.object(capture, "get_foreground_hwnd", return_value=22))
        get_snapshot = stack.enter_context(patch.object(capture, "snapshot_clipboard", return_value=snapshot))
        current = stack.enter_context(patch.object(capture, "clipboard_unchanged", return_value=True))
        info = stack.enter_context(patch.object(capture, "get_foreground_info", return_value=("Edge", "标题")))
        ctrl_c = stack.enter_context(patch.object(capture, "send_ctrl_c"))
        read = stack.enter_context(patch.object(capture, "read_clipboard_after_copy", return_value=copied))
        restore = stack.enter_context(patch.object(capture, "restore_clipboard"))
        append = stack.enter_context(patch.object(storage, "append_note", return_value=row))
        count = stack.enter_context(patch.object(storage, "count_today", side_effect=OSError))

        hooks._do_trigger(22)
        check("capture flow: 元数据和复制结果属于待摘录窗口",
              info.call_args.args == (22,) and read.call_args.args == (12, 22))
        check("capture flow: 成功回调直接收到笔记",
              hooks._on_saved.call_args.args == (row,) and not count.called and
              restore.call_args.args == (snapshot, copied) and
              append.call_args.args == ("摘录", "Edge", "标题", "sample-path"))

        hooks._on_saved = None
        hooks._do_trigger(22)
        check("capture flow: 计数异常仍报告保存成功", hooks._notify.call_args.args[0] == "ok")
        append.return_value = {"id": None, "index_pending": True}
        hooks._do_trigger(22)
        check("capture flow: 暂不可索引时仍告知 Markdown 已写入",
              "Markdown" in hooks._notify.call_args.args[1] and count.call_count == 1)

        for label, windows in (("复制前", [99]), ("快照后", [22, 99]), ("读取后", [22, 22, 99])):
            ctrl_c.reset_mock()
            restore.reset_mock()
            append.reset_mock()
            foreground.side_effect = windows
            hooks._do_trigger(22)
            check(f"capture flow: {label}切窗取消，不恢复剪贴板或写入",
                  ctrl_c.called == (label == "读取后") and not restore.called and not append.called)
        foreground.side_effect = None

        for label, blocked, unchanged in (
            ("剪贴板占用", None, True),
            ("剪贴板有不能恢复的格式", capture.ClipboardSnapshot(12, None), True),
            ("快照之后、复制前内容变化", snapshot, False),
        ):
            get_snapshot.return_value = blocked
            current.return_value = unchanged
            ctrl_c.reset_mock()
            restore.reset_mock()
            append.reset_mock()
            hooks._do_trigger(22)
            check(f"capture flow: {label}时无复制、恢复或写入",
                  not ctrl_c.called and not restore.called and not append.called)

        get_snapshot.return_value = snapshot
        current.return_value = True
        for label, stopped, paused, result in (
            ("复制未更新", False, False, None),
            ("暂停", False, True, copied),
            ("退出", True, False, copied),
        ):
            restore.reset_mock()
            append.reset_mock()

            def finish_copy(*_):
                if stopped:
                    hooks._stopping.set()
                if paused:
                    hooks.state.paused = True
                return result

            read.side_effect = finish_copy
            hooks._do_trigger(22)
            check(f"capture flow: {label}时无恢复或写入", not restore.called and not append.called)
            hooks.state.paused = False
            hooks._stopping.clear()

        hooks._held_modifiers.add(0xA2)
        ctrl_c.reset_mock()
        restore.reset_mock()
        append.reset_mock()
        hooks._do_trigger(22)
        check("capture flow: 复制前重新按住修饰键，取消以免向前台发送错误快捷键",
              not ctrl_c.called and not restore.called and not append.called)


def ui_make_icon():
    import ui
    img = ui.make_icon_image()
    return img is not None and img.size[0] > 0


# ---------- 图片取字 ----------

def test_ocr():
    import ocr

    check("ocr: 汉字之间的空格被去掉", ocr.normalize_text("中 文 测 试") == "中文测试")
    check("ocr: 英文单词之间保留单空格", ocr.normalize_text("Hello   World") == "Hello World")
    check("ocr: 快捷键后面的汉字不被粘连",
          ocr.normalize_text("Ctrl + Alt + Q 保存摘录") == "Ctrl + Alt + Q 保存摘录")
    check("ocr: 中文标点两侧不留空格", ocr.normalize_text("a， b。 c") == "a，b。c")
    check("ocr: 保留段落之间的空行",
          ocr.normalize_text("第一行\n\n  第二行  ") == "第一行\n\n第二行")
    check("ocr: 引擎名与可用性一致", (ocr.engine_name() != "") == ocr.available())
    if not ocr.available():
        check("ocr: 没有引擎时引擎名为空", ocr.engine_name() == "")
        return
    from PIL import Image, ImageDraw, ImageFont
    image = Image.new("RGB", (520, 90), "white")
    ImageDraw.Draw(image).text(
        (18, 24), "图片取字自测 2026", fill=(20, 26, 38),
        font=ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 28))
    check("ocr: 能识别出图片里的中文", "图片取字自测" in ocr.recognize(image))


def test_config():
    cfg = config.load_config()
    check("config: 默认值齐全", "save_dir" in cfg and "max_len" in cfg)
    cfg["_selftest_flag"] = True
    config.save_config(cfg)
    check("config: 保存后读回", config.load_config().get("_selftest_flag") is True)
    cfg.pop("_selftest_flag", None)
    config.save_config(cfg)


# ---------- 启动回归（真实 Tk；托盘、提示和全局监听使用替身） ----------


def test_startup():
    import tkinter as tk
    from unittest.mock import Mock, patch
    import main as app

    # 当前文件在 import storage 之前已经设置隔离 QUICKNOTE_HOME。
    # 首次向导必须在隐藏根窗口的条件下真实映射；定时关闭避免人工操作。
    root = tk.Tk()
    root.withdraw()

    def close_wizard():
        windows = [w for w in root.winfo_children()
                   if isinstance(w, tk.Toplevel)]
        check("startup: 首次向导可见", any(w.winfo_ismapped() for w in windows))
        for w in windows:
            w.destroy()

    try:
        root.after(300, close_wizard)
        app.ui.SetupWizard(root, dict(config.DEFAULTS))
    finally:
        root.destroy()

    # 同进程第二次 claim 与另一个启动进程使用同样的 Windows named-object
    # 路径；事件须为 auto-reset，释放所有句柄后新启动能再次取得所有权。
    wait = app.win32event.WaitForSingleObject
    handles = app._claim_instance()
    check("startup: 首个实例获得所有权", handles is not None)
    if handles is not None:
        try:
            second = app._claim_instance()
            check("startup: 重复实例退出", second is None)
            if second is not None:
                app._release_instance(second)
            check("startup: 重复启动发送唤醒事件", wait(handles[1], 0) == 0)
            check("startup: 唤醒事件自动复位", wait(handles[1], 0) == 258)
        finally:
            app._release_instance(handles)
        fresh = app._claim_instance()
        check("startup: 退出后可以重新启动", fresh is not None)
        if fresh is not None:
            app._release_instance(fresh)

    real_tk = tk.Tk

    def run_app_case(background=False, reopen=False):
        tray = Mock()
        toast = Mock()
        roots = []
        case = "后台" if background else ("重复启动" if reopen else "手动")
        reached = []

        def panel_windows(root):
            return [w for w in root.winfo_children()
                    if isinstance(w, tk.Toplevel) and w.title() == "随手笔记"]

        def make_root():
            root = real_tk()
            roots.append(root)

            def finish():
                # 多个 Tk 测试共用一个进程，退出前清除本轮定时回调。
                for callback_id in root.tk.call("after", "info"):
                    root.after_cancel(callback_id)
                root.quit()

            def verify_reopened(panel):
                try:
                    windows = panel_windows(root)
                    check("startup: 重复启动复用已有面板",
                          len(windows) == 1 and windows[0] is panel)
                    check("startup: 重复启动恢复最小化面板",
                          panel.state() == "normal" and panel.winfo_ismapped())
                    reached.append(True)
                except Exception as exc:
                    check(f"startup: 重复启动检查异常 {exc}", False)
                finally:
                    finish()

            def signal_reopen(panel):
                try:
                    check("startup: 面板已最小化", panel.state() == "iconic")
                    second = app._claim_instance()
                    check("startup: 运行中重复实例退出", second is None)
                    if second is not None:
                        app._release_instance(second)
                    root.after(600, verify_reopened, panel)
                except Exception as exc:
                    check(f"startup: 唤醒请求异常 {exc}", False)
                    finish()

            def inspect():
                try:
                    windows = panel_windows(root)
                    if background:
                        check("startup: 后台启动不显示面板", not windows)
                    else:
                        check("startup: 手动启动显示笔记面板",
                              len(windows) == 1 and windows[0].winfo_ismapped())
                    if reopen and len(windows) == 1:
                        windows[0].iconify()
                        root.after(150, signal_reopen, windows[0])
                        return
                    reached.append(True)
                except Exception as exc:
                    check(f"startup: {case}启动检查异常 {exc}", False)
                finish()

            def timeout():
                check(f"startup: {case}启动按时完成", False)
                finish()

            root.after(300, inspect)
            root.after(5000, timeout)
            return root

        cfg = dict(config.DEFAULTS, save_dir=config.app_dir())
        argv = [app.__file__] + (["--background"] if background else [])
        try:
            with patch.object(app.tk, "Tk", side_effect=make_root), \
                    patch.object(app.config, "load_config", return_value=cfg), \
                    patch.object(app.hooks, "start_listeners", return_value=()) as start, \
                    patch.object(app.hooks, "stop_listeners") as stop, \
                    patch.object(app.ui, "build_tray", return_value=tray), \
                    patch.object(app.ui, "ToastManager", return_value=toast), \
                    patch.object(app.sys, "argv", argv):
                check(f"startup: {case}启动正常退出", app.main() == 0)
                check(f"startup: {case}启动执行窗口检查", bool(reached))
                check(f"startup: {case}启动请求监听一次", start.call_count == 1)
                check(f"startup: {case}启动清理监听", stop.call_count == 1)
                check(f"startup: {case}启动清理托盘", tray.stop.call_count == 1)
        finally:
            for root in roots:
                try:
                    root.destroy()
                except tk.TclError:
                    pass

    run_app_case()
    run_app_case(background=True)
    run_app_case(reopen=True)

if __name__ == "__main__":
    test_state()
    test_hotkey()
    test_storage()
    test_storage_recovery()
    test_capture()
    test_capture_flow()
    test_ocr()
    test_config()
    if "--headless" not in sys.argv:
        test_startup()
    print("-" * 40)
    if FAILED:
        print(f"FAILED: {len(FAILED)} -> {FAILED}")
        sys.exit(1)
    print(f"ALL PASS ({CHECK_COUNT} checks)")

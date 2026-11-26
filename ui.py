"""UI 层：托盘图标、保存 toast、图片取字、管理面板、首次设置向导（tkinter + pystray）。"""
import os
import queue
import sqlite3
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox, ttk

import pystray
from PIL import Image, ImageDraw, ImageFont, ImageGrab, ImageTk

import capture
import config
import ocr
import snip
import storage

FONT = "Microsoft YaHei UI"

BG = "#f1f4f9"          # 页面底色
SURFACE = "#ffffff"     # 卡片
SOFT = "#f7f9fd"        # 卡片内的浅色块
BORDER = "#dbe3ef"
TEXT = "#16202e"
MUTED = "#68788f"
ACCENT = "#2563eb"
ACCENT_DARK = "#1d4ed8"
ACCENT_SOFT = "#e8f0ff"
DANGER = "#cf3b45"
OK = "#12805c"

_styles_ready = False


# ---------- 图标 ----------


def make_icon_image():
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([4, 4, 60, 60], radius=14, fill=(37, 99, 235, 255))
    font = None
    for name in ("segoeuib.ttf", "segoeui.ttf", "arialbd.ttf"):
        try:
            font = ImageFont.truetype(name, 34)
            break
        except Exception:
            continue
    if font is None:
        font = ImageFont.load_default()
    d.text((32, 31), "Q", fill="white", font=font, anchor="mm")
    return img


def _icons(master):
    """生成并缓存窗口/标题用的图标，返回 (小图标, 大图标)。"""
    cache = getattr(master, "_quicknote_icons", None)
    if cache is None:
        base = make_icon_image()
        cache = {
            "small": ImageTk.PhotoImage(base.resize((20, 20), Image.LANCZOS)),
            "logo": ImageTk.PhotoImage(base.resize((34, 34), Image.LANCZOS)),
            "icon": ImageTk.PhotoImage(base),
        }
        master._quicknote_icons = cache
    return cache


# ---------- 主题 ----------


def _configure_styles(root):
    global _styles_ready
    style = ttk.Style(root)
    if _styles_ready:
        return style
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    style.configure(".", font=(FONT, 10), background=BG, foreground=TEXT)

    # 按钮
    style.configure("Primary.TButton", background=ACCENT, foreground="#ffffff",
                    borderwidth=0, relief="flat", padding=(16, 8),
                    font=(FONT, 10, "bold"))
    style.map("Primary.TButton",
              background=[("pressed", "#1740b8"), ("active", ACCENT_DARK),
                          ("disabled", "#a9bdf0")],
              foreground=[("disabled", "#f2f6ff")])

    style.configure("Secondary.TButton", background=SURFACE, foreground=TEXT,
                    borderwidth=1, relief="flat", padding=(14, 7),
                    bordercolor=BORDER, lightcolor=SURFACE, darkcolor=SURFACE)
    style.map("Secondary.TButton",
              background=[("pressed", "#e7eef9"), ("active", "#f2f6fc")],
              bordercolor=[("active", "#b9c7db")],
              foreground=[("disabled", "#a3b0c2")])

    style.configure("Ghost.TButton", background=BG, foreground=MUTED,
                    borderwidth=0, relief="flat", padding=(10, 7))
    style.map("Ghost.TButton",
              background=[("pressed", "#dde5f2"), ("active", "#e6ecf5")],
              foreground=[("active", TEXT), ("disabled", "#aeb9c8")])

    style.configure("Danger.TButton", background=BG, foreground=DANGER,
                    borderwidth=0, relief="flat", padding=(10, 7))
    style.map("Danger.TButton",
              background=[("pressed", "#fbe1e2"), ("active", "#fdeaea")],
              foreground=[("active", "#b3232c"), ("disabled", "#c9a9ac")])

    style.configure("Card.TButton", background=SURFACE, foreground=MUTED,
                    borderwidth=0, relief="flat", padding=(8, 5))
    style.map("Card.TButton",
              background=[("pressed", "#e7eef9"), ("active", SOFT)],
              foreground=[("active", TEXT)])

    # 输入框
    for name, fill in (("Search.TEntry", SURFACE), ("Path.TEntry", SURFACE)):
        style.configure(name, fieldbackground=fill, background=fill,
                        bordercolor=BORDER, lightcolor=fill, darkcolor=fill,
                        foreground=TEXT, insertcolor=TEXT, relief="flat",
                        padding=(8, 6) if name == "Search.TEntry" else (2, 3))
        style.map(name, bordercolor=[("focus", ACCENT)],
                  lightcolor=[("focus", ACCENT)], darkcolor=[("focus", ACCENT)])
    style.configure("Path.TEntry", foreground=MUTED, padding=(2, 3))

    # 列表
    style.configure("QuickNote.Treeview", background=SURFACE, fieldbackground=SURFACE,
                    foreground=TEXT, rowheight=32, borderwidth=0, relief="flat",
                    font=(FONT, 10))
    style.map("QuickNote.Treeview",
              background=[("selected", ACCENT_SOFT)],
              foreground=[("selected", TEXT)])
    style.configure("QuickNote.Treeview.Heading", background=SOFT, foreground=MUTED,
                    relief="flat", borderwidth=0, padding=(8, 7),
                    font=(FONT, 9, "bold"))
    style.map("QuickNote.Treeview.Heading", background=[("active", "#eef3fb")])
    style.layout("QuickNote.Treeview", [
        ("QuickNote.Treeview.treearea", {"sticky": "nswe"}),
    ])

    # 滚动条
    style.configure("Slim.Vertical.TScrollbar", gripcount=0, arrowsize=8, width=10,
                    background="#c6d1e1", darkcolor=SURFACE, lightcolor=SURFACE,
                    troughcolor=SURFACE, bordercolor=SURFACE, arrowcolor="#64748b",
                    relief="flat")
    style.map("Slim.Vertical.TScrollbar",
              background=[("active", "#a8b7cc"), ("pressed", "#93a5be")])
    style.layout("Slim.Vertical.TScrollbar", [
        ("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
            ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"}),
        ]}),
    ])

    # 分页
    style.configure("Card.TNotebook", background=SURFACE, borderwidth=0,
                    tabmargins=(0, 0, 0, 0))
    style.configure("Card.TNotebook.Tab", background=SOFT, foreground=MUTED,
                    padding=(12, 5), borderwidth=0, font=(FONT, 9))
    style.map("Card.TNotebook.Tab",
              background=[("selected", SURFACE), ("active", "#eef3fb")],
              foreground=[("selected", ACCENT)])

    style.configure("Card.TPanedwindow", background=BG, borderwidth=0)

    _styles_ready = True
    return style


def _card(parent, **pack):
    """白色卡片：1px 描边 + 白底，所有子控件都放在上面。"""
    frame = tk.Frame(parent, bg=SURFACE, highlightbackground=BORDER,
                     highlightcolor=BORDER, highlightthickness=1, bd=0)
    if pack:
        frame.pack(**pack)
    return frame


def _label(parent, text="", *, fg=TEXT, bg=SURFACE, size=10, bold=False, **kwargs):
    font = (FONT, size, "bold") if bold else (FONT, size)
    return tk.Label(parent, text=text, bg=bg, fg=fg, font=font, bd=0, **kwargs)


def _center(win, width, height):
    win.update_idletasks()
    screen_w, screen_h = win.winfo_screenwidth(), win.winfo_screenheight()
    x = max(0, (screen_w - width) // 2)
    y = max(0, (screen_h - height) // 3)
    win.geometry(f"{width}x{height}+{x}+{y}")


# ---------- 开机自启 ----------


def _autostart_command() -> str:
    exe = sys.executable
    if getattr(sys, "frozen", False):
        return f'"{exe}" --background'
    if exe.lower().endswith("python.exe"):
        pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.exists(pyw):
            exe = pyw
    script = os.path.abspath(sys.argv[0]) if sys.argv and sys.argv[0] else ""
    return f'"{exe}" "{script}" --background'


def _run_key():
    import winreg

    return winreg.OpenKey(
        winreg.HKEY_CURRENT_USER,
        r"Software\Microsoft\Windows\CurrentVersion\Run",
        0,
        winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE,
    )


def set_autostart(enable: bool) -> bool:
    import winreg

    try:
        key = _run_key()
        with key:
            if enable:
                winreg.SetValueEx(key, "QuickNote", 0, winreg.REG_SZ,
                                  _autostart_command())
            else:
                try:
                    winreg.DeleteValue(key, "QuickNote")
                except FileNotFoundError:
                    pass
        return True
    except Exception:
        return False


def is_autostart() -> bool:
    import winreg

    try:
        key = _run_key()
        with key:
            value, _ = winreg.QueryValueEx(key, "QuickNote")
        return value.casefold() == _autostart_command().casefold()
    except Exception:
        return False


# ---------- 托盘 ----------


def build_tray(root, cfg, actions):
    """actions: open_panel/open_folder/toggle_pause/toggle_autostart/quit,
    image（可选）, is_paused()->bool, is_autostart()->bool, has_ocr()->bool"""
    image = make_icon_image()

    def _wrap(name):
        return lambda icon, item: root.after(0, actions[name])

    items = [
        pystray.MenuItem("打开笔记面板", _wrap("open_panel"), default=True),
        pystray.MenuItem("图片取字（截图）", _wrap("image"),
                         enabled=lambda item: actions.get("has_ocr", lambda: True)()),
        pystray.MenuItem("打开保存文件夹", _wrap("open_folder")),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("暂停监听", _wrap("toggle_pause"),
                         checked=lambda item: actions["is_paused"]()),
        pystray.MenuItem("开机自启", _wrap("toggle_autostart"),
                         checked=lambda item: actions["is_autostart"]()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("退出", _wrap("quit")),
    ]
    if "image" not in actions:
        items.pop(1)
    menu = pystray.Menu(*items)
    return pystray.Icon("QuickNote", image, "随手笔记 QuickNote", menu)


# ---------- Toast（线程安全：listener 线程入队，主线程渲染） ----------


class ToastManager:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self._visible = None
        self._poll()

    def show(self, kind: str, msg: str, *, action=None, on_display=None):
        self.q.put((kind, msg, action, on_display))

    def _poll(self):
        while True:
            try:
                kind, msg, action, on_display = self.q.get_nowait()
            except queue.Empty:
                break
            if on_display is not None:
                try:
                    on_display()
                except Exception:
                    self.root.report_callback_exception(*sys.exc_info())
            self._spawn(kind, msg, action)
        self.root.after(60, self._poll)

    def _spawn(self, kind: str, msg: str, action=None):
        if self._visible is not None:
            self._close(self._visible)
        accent = {"ok": OK, "warn": DANGER, "info": "#24324a"}.get(kind, "#24324a")
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        frame = tk.Frame(win, bg="#ffffff", highlightbackground=BORDER,
                         highlightthickness=1)
        frame.pack(fill="both", expand=True)
        tk.Frame(frame, bg=accent, width=3).pack(side="left", fill="y")
        text = tk.Label(
            frame, text=msg, bg="#ffffff", fg=TEXT, justify="left", wraplength=330,
            font=(FONT, 10), padx=14, pady=12,
        )
        text.pack(side="left")
        if action is not None:
            ttk.Button(frame, text="查看", style="Secondary.TButton", width=5,
                       command=lambda: self._activate(win, action)).pack(
                side="right", padx=(0, 12), pady=10)
        win.bind("<Escape>", lambda event: self._close(win))
        win.update_idletasks()
        x = max(0, win.winfo_screenwidth() - win.winfo_reqwidth() - 40)
        y = max(0, win.winfo_screenheight() - win.winfo_reqheight() - 64)
        win.geometry(f"+{x}+{y}")
        self._visible = win
        win.after(7000 if action is not None else 4000, self._close, win)

    def _activate(self, win, action):
        self._close(win)
        action()

    def _close(self, win):
        if self._visible is win:
            self._visible = None
        if win.winfo_exists():
            win.destroy()


# ---------- 图片取字 ----------


def _clipboard_image():
    """取剪贴板里的图片；剪贴板是文件列表时读第一张图。"""
    try:
        data = ImageGrab.grabclipboard()
    except Exception:
        return None
    if isinstance(data, Image.Image):
        return data
    if isinstance(data, list):
        for path in data:
            if os.path.isfile(path) and os.path.splitext(path)[1].lower() in (
                    ".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tif", ".tiff"):
                try:
                    return Image.open(path).convert("RGB")
                except Exception:
                    return None
    return None


class OcrDialog:
    """识别结果对话框：先在后台识别，识别完把文本填进来，可直接改再保存。"""

    def __init__(self, root, cfg, image, *, source="区域截图", notify=None, on_saved=None):
        self.cfg = cfg
        self.source = source
        self.notify = notify
        self.on_saved = on_saved
        self.image = image
        self.text_result = None
        self.error = None
        self.elapsed = 0.0
        self.started = time.time()

        icons = _icons(root)
        self.win = tk.Toplevel(root)
        self.win.title("图片取字")
        _configure_styles(self.win)
        self.win.configure(bg=BG)
        try:
            self.win.iconphoto(True, icons["icon"])
        except tk.TclError:
            pass
        self.win.minsize(460, 340)
        _center(self.win, 680, 600)

        header = tk.Frame(self.win, bg=BG)
        header.pack(fill="x", padx=16, pady=(14, 8))
        _label(header, "图片取字", size=14, bg=BG, bold=True).pack(side="left")
        self.hint = _label(header, f"{source} · 正在识别…", size=9, bg=BG, fg=MUTED)
        self.hint.pack(side="left", padx=(10, 0), pady=(2, 0))

        footer = tk.Frame(self.win, bg=BG)
        footer.pack(side="bottom", fill="x", padx=16, pady=(10, 14))
        self.notice = _label(footer, "识别结果可以直接修改，再存入笔记。", size=9,
                             bg=BG, fg=MUTED)
        self.notice.pack(side="left")
        self.save_button = ttk.Button(footer, text="存入笔记", style="Primary.TButton",
                                      command=self._save, state="disabled")
        self.save_button.pack(side="right")
        self.copy_button = ttk.Button(footer, text="复制文字", style="Secondary.TButton",
                                      command=self._copy)
        self.copy_button.pack(side="right", padx=(0, 8))
        ttk.Button(footer, text="关闭", style="Ghost.TButton",
                   command=self._close).pack(side="right", padx=(0, 4))

        card = _card(self.win, fill="both", expand=True, padx=16)
        body = tk.Frame(card, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=10, pady=10)
        self.text = tk.Text(
            body, wrap="word", state="disabled", bd=0, highlightthickness=0,
            bg=SOFT, fg=TEXT, font=(FONT, 11), padx=12, pady=10,
            spacing1=2, spacing3=3, insertbackground=ACCENT, height=14,
            selectbackground=ACCENT_SOFT, selectforeground=TEXT,
        )
        scroll = ttk.Scrollbar(body, orient="vertical", command=self.text.yview,
                               style="Slim.Vertical.TScrollbar")
        self.text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        self.text.insert("1.0", "正在识别…")
        self.text.bind("<Control-Return>", lambda event: self._save())

        self.win.bind("<Escape>", lambda event: self._close())
        self.win.protocol("WM_DELETE_WINDOW", self._close)

        threading.Thread(target=self._work, daemon=True).start()
        self.win.after(100, self._poll)

    # -- 后台识别 ---------------------------------------------------------
    def _work(self):
        try:
            self.text_result = ocr.recognize(self.image)
        except ocr.OcrUnavailable as error:
            self.error = f"没有可用的识别引擎：{error}"
        except Exception as error:  # 模型、内存、图像解码等
            self.error = f"识别失败：{error}"
        self.elapsed = time.time() - self.started

    def _poll(self):
        if self.text_result is None and self.error is None:
            self.win.after(120, self._poll)
            return
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        if self.error:
            self.text.insert("1.0", self.error)
            self.notice.configure(text="可以把图片换成更清楚的一版再试。", fg=DANGER)
            self.hint.configure(text=f"{self.source} · 识别失败")
        elif self.text_result.strip():
            self.text.insert("1.0", self.text_result)
            self.save_button.configure(state="normal")
            self.hint.configure(
                text=f"{self.source} · {ocr.engine_name()} · {self.elapsed:.1f} 秒")
            self.notice.configure(text="识别结果可以直接修改，再存入笔记。")
        else:
            self.text.insert("1.0", "没有识别到文字。可以换一块区域，或裁掉多余留白。")
            self.notice.configure(text="没有识别到文字。", fg=MUTED)
            self.hint.configure(
                text=f"{self.source} · {ocr.engine_name()} · {self.elapsed:.1f} 秒")
        self.text.configure(state="disabled")

    # -- 动作 -------------------------------------------------------------
    def _text_content(self):
        if self.error or self.text_result is None:
            return ""
        return self.text.get("1.0", "end").strip()

    def _copy(self):
        content = self._text_content()
        if not content:
            return
        if capture.write_clipboard_text(content):
            self.notice.configure(text="文字已复制。", fg=OK)
        else:
            self.notice.configure(text="复制失败，可以选中文字后手动复制。", fg=DANGER)

    def _save(self):
        content = self._text_content()
        if not content:
            self.notice.configure(text="没有可保存的文字。", fg=DANGER)
            return
        directory = self.cfg.get("save_dir") or ""
        if not os.path.isdir(directory):
            self.notice.configure(text="保存目录不可用，请先在面板里重新选择。", fg=DANGER)
            return
        self.save_button.configure(state="disabled")
        try:
            note = storage.append_note(content, "图片", self.source, directory,
                                       self.cfg.get("max_len", 5000))
        except (OSError, ValueError, sqlite3.Error) as error:
            self.save_button.configure(state="normal")
            self.notice.configure(text=f"保存失败：{error}", fg=DANGER)
            return
        self._close()
        if self.on_saved is not None:
            self.on_saved(note)
        elif self.notify is not None:
            self.notify("ok", f"已保存 · {os.path.basename(note['file'])}")

    def _close(self):
        try:
            self.win.destroy()
        except tk.TclError:
            pass


def start_image_capture(root, cfg, notify=None, on_saved=None, mode="region"):
    """图片取字入口：region 区域截图 / clipboard 剪贴板 / file 图片文件。"""
    if not ocr.available():
        if notify is not None:
            notify("warn", "未安装图片识别组件，请运行 pip install rapidocr-onnxruntime")
        return

    def show(image, source):
        OcrDialog(root, cfg, image, source=source, notify=notify, on_saved=on_saved)

    if mode == "clipboard":
        image = _clipboard_image()
        if image is None:
            if notify is not None:
                notify("info", "剪贴板里没有图片。可以先用其它工具截图复制。")
            return
        show(image, "剪贴板图片")
        return
    if mode == "file":
        path = filedialog.askopenfilename(
            parent=root, title="选择图片",
            filetypes=[("图片", "*.png *.jpg *.jpeg *.bmp *.gif *.webp *.tif *.tiff"),
                       ("所有文件", "*.*")])
        if not path:
            return
        try:
            image = Image.open(path)
            image.load()
        except Exception as error:
            if notify is not None:
                notify("warn", f"这张图片打不开：{error}")
            return
        show(image.convert("RGB"), os.path.basename(path))
        return
    snip.SnipOverlay(root, lambda image: show(image, "区域截图"))


# ---------- 首次设置向导 ----------


class SetupWizard:
    def __init__(self, root, cfg):
        self.cfg = cfg
        _configure_styles(root)
        icons = _icons(root)
        self.win = tk.Toplevel(root)
        self.win.title("欢迎使用随手笔记")
        self.win.configure(bg=SURFACE)
        self.win.resizable(False, False)
        self.win.protocol("WM_DELETE_WINDOW", self._cancel)
        try:
            self.win.iconphoto(True, icons["icon"])
        except tk.TclError:
            pass
        _center(self.win, 560, 380)

        head = tk.Frame(self.win, bg=SURFACE)
        head.pack(fill="x", padx=28, pady=(26, 6))
        tk.Label(head, image=icons["logo"], bg=SURFACE).pack(side="left")
        _label(head, "随手笔记", size=17, bold=True).pack(side="left", padx=(12, 0))
        _label(head, "QuickNote", size=9, fg=MUTED).pack(side="left", padx=(8, 0),
                                                           pady=(6, 0))
        _label(self.win, "选中文字后按 Ctrl + Alt + Q，截图上按 Ctrl + Alt + A。\n"
                         "摘录会按天保存成 Markdown 文件，索引保存在本机。",
               size=10, fg=MUTED, justify="left").pack(fill="x", padx=30, pady=(4, 18))

        _label(self.win, "先选一个保存文件夹（建议设为你的 Obsidian Inbox）",
               size=10).pack(fill="x", padx=30)
        row = tk.Frame(self.win, bg=SURFACE)
        row.pack(fill="x", padx=30, pady=(8, 0))
        default_dir = os.path.join(os.path.expanduser("~"), "Documents")
        self.dir_var = tk.StringVar(value=default_dir)
        ttk.Entry(row, textvariable=self.dir_var, style="Search.TEntry").pack(
            side="left", fill="x", expand=True, ipady=1)
        ttk.Button(row, text="浏览…", style="Secondary.TButton",
                   command=self._browse).pack(side="left", padx=(8, 0))

        btns = tk.Frame(self.win, bg=SOFT, highlightbackground=BORDER,
                        highlightthickness=1)
        btns.pack(fill="x", side="bottom")
        inner = tk.Frame(btns, bg=SOFT)
        inner.pack(fill="x", padx=18, pady=12)
        ttk.Button(inner, text="开始使用", style="Primary.TButton",
                   command=self._confirm).pack(side="right")
        ttk.Button(inner, text="退出", style="Ghost.TButton",
                   command=self._cancel).pack(side="right", padx=(0, 8))

        self.win.wait_visibility()
        self.win.lift()
        self.win.focus_force()
        self.win.grab_set()
        root.wait_window(self.win)

    def _browse(self):
        d = filedialog.askdirectory(parent=self.win,
                                    initialdir=self.dir_var.get() or "/")
        if d:
            self.dir_var.set(d)

    def _confirm(self):
        d = self.dir_var.get().strip()
        if not d:
            messagebox.showwarning("提示", "请先选择保存文件夹", parent=self.win)
            return
        try:
            os.makedirs(d, exist_ok=True)
        except OSError as e:
            messagebox.showerror("无法创建文件夹", str(e), parent=self.win)
            return
        d = os.path.abspath(d)
        try:
            config.save_config({**self.cfg, "save_dir": d})
        except OSError:
            messagebox.showerror("保存设置失败", "请检查配置目录是否可写。", parent=self.win)
            return
        self.cfg["save_dir"] = d
        self.win.destroy()

    def _cancel(self):
        self.win.destroy()


# ---------- 知识库 ----------


class KnowledgePane(tk.Frame):
    """显示索引内的统计，分组作用于同一个摘录列表。"""
    GROUPS = (
        ("day", "日期", "days"),
        ("source", "应用", "sources"),
        ("topic", "主题", "topics"),
    )

    def __init__(self, parent, on_group):
        super().__init__(parent, bg=SURFACE, highlightbackground=BORDER,
                         highlightthickness=1, bd=0, width=236)
        self.on_group = on_group
        self.trees = {}
        self.metrics = {key: tk.StringVar(master=self, value="—")
                        for key in ("total", "today", "last_7_days")}
        self.message = tk.StringVar(master=self)

        top = tk.Frame(self, bg=SURFACE)
        top.pack(fill="x", padx=14, pady=(14, 0))
        _label(top, "知识库", size=11, bold=True).pack(anchor="w")

        metrics = tk.Frame(self, bg=SOFT)
        metrics.pack(fill="x", padx=14, pady=(10, 8))
        for column, (key, label) in enumerate(
            (("total", "全部"), ("today", "今天"), ("last_7_days", "近 7 天"))
        ):
            metrics.columnconfigure(column, weight=1, uniform="knowledge")
            tk.Label(metrics, textvariable=self.metrics[key], bg=SOFT, fg=TEXT,
                     font=(FONT, 15, "bold")).grid(row=0, column=column, sticky="ew",
                                                   pady=(8, 0))
            tk.Label(metrics, text=label, bg=SOFT, fg=MUTED,
                     font=(FONT, 8)).grid(row=1, column=column, sticky="ew",
                                          pady=(0, 8))

        self.message_label = tk.Label(
            self, textvariable=self.message, bg=SURFACE, fg=MUTED, justify="left",
            anchor="w", wraplength=196, font=(FONT, 8),
        )
        self.message_label.pack(fill="x", padx=14, pady=(0, 8))

        tabs = ttk.Notebook(self, style="Card.TNotebook")
        tabs.pack(fill="both", expand=True, padx=10, pady=(0, 12))
        for kind, label, _ in self.GROUPS:
            page = tk.Frame(tabs, bg=SURFACE)
            tabs.add(page, text=label)
            tree = ttk.Treeview(page, columns=("group", "count"), show="headings",
                                selectmode="browse", height=5,
                                style="QuickNote.Treeview")
            tree.heading("group", text="分组")
            tree.heading("count", text="条数")
            tree.column("group", width=112, minwidth=88)
            tree.column("count", width=42, minwidth=42, anchor="center", stretch=False)
            scrollbar = ttk.Scrollbar(page, orient="vertical", command=tree.yview,
                                      style="Slim.Vertical.TScrollbar")
            scrollbar.pack(side="right", fill="y")
            tree.configure(yscrollcommand=scrollbar.set)
            tree.pack(side="left", fill="both", expand=True)
            tree.bind("<ButtonRelease-1>", lambda event, k=kind: self._click_group(k, event))
            tree.bind("<Return>", lambda event, k=kind: self._choose_group(k))
            self.trees[kind] = tree

    def _click_group(self, kind, event):
        item = self.trees[kind].identify_row(event.y)
        if item:
            self._choose_group(kind, item)

    def _choose_group(self, kind, item=None):
        tree = self.trees[kind]
        selected = item or tree.focus()
        if selected:
            self.on_group(kind, tree.set(selected, "group"))
        return "break"

    def refresh(self, summary, active_group=None):
        for key, variable in self.metrics.items():
            variable.set(f"{summary[key]:,}")
        self.message.set("点击分组筛选摘录" if summary["total"] else
                         "保存第一条摘录后，这里会显示统计。")
        for kind, _, summary_key in self.GROUPS:
            tree = self.trees[kind]
            view = tree.yview()[0]
            previous_focus = tree.focus()
            focused_value = tree.set(previous_focus, "group") if previous_focus else None
            children = tree.get_children()
            if children:
                tree.delete(*children)
            for row in summary[summary_key]:
                value = row["value"]
                item = tree.insert("", "end", values=(value, row["count"]))
                if value == focused_value:
                    tree.focus(item)
                if active_group == (kind, value):
                    tree.selection_set(item)
            tree.yview_moveto(view)


# ---------- 管理面板 ----------


class NotesPanel:
    def __init__(self, root, cfg, *, on_pause=None, is_paused=None,
                 notify=None, on_saved=None):
        self.cfg = cfg
        self.on_pause = on_pause
        self.is_paused = is_paused
        self.notify = notify
        self.on_saved = on_saved
        self._query = ""
        self._group = None
        self._knowledge_open = False
        self._rows = {}
        self._previewed_note = None

        _configure_styles(root)
        icons = _icons(root)
        self.win = tk.Toplevel(root)
        self.win.title("随手笔记")
        self.win.configure(bg=BG)
        try:
            self.win.iconphoto(True, icons["icon"])
        except tk.TclError:
            pass
        self.win.minsize(760, 520)

        self.kw = tk.StringVar(master=self.win)
        self.count_var = tk.StringVar(master=self.win)
        self.notice_var = tk.StringVar(master=self.win)
        self.location_var = tk.StringVar(master=self.win)
        self.monitor_var = tk.StringVar(master=self.win)
        self.source_var = tk.StringVar(master=self.win)
        self.group_var = tk.StringVar(master=self.win)
        self.time_var = tk.StringVar(master=self.win)

        self._build_header()
        self._build_toolbar()
        self._build_footer()
        self._build_workspace()
        self.win.bind("<Control-f>", self._focus_search)
        self.win.bind("<Control-q>", lambda event: self._start_image("region"))
        self._fit_window()
        self.update_status()
        self.refresh()

    def _fit_window(self):
        """按内容自然尺寸开窗，避免底部按钮被挤出可视区。"""
        self.win.update_idletasks()
        screen_w = self.win.winfo_screenwidth()
        screen_h = self.win.winfo_screenheight()
        width = max(1000, min(self.win.winfo_reqwidth(), int(screen_w * 0.92)))
        height = max(660, min(self.win.winfo_reqheight(), int(screen_h * 0.9)))
        _center(self.win, width, height)

    # -- 顶部 -------------------------------------------------------------
    def _build_header(self):
        header = tk.Frame(self.win, bg=SURFACE, highlightbackground=BORDER,
                          highlightthickness=1)
        header.pack(fill="x")
        inner = tk.Frame(header, bg=SURFACE)
        inner.pack(fill="x", padx=18, pady=13)

        icons = _icons(self.win)
        tk.Label(inner, image=icons["logo"], bg=SURFACE).pack(side="left")
        title_box = tk.Frame(inner, bg=SURFACE)
        title_box.pack(side="left", padx=(12, 0))
        _label(title_box, "随手笔记", size=14, bold=True).pack(anchor="w")
        _label(title_box, "Ctrl + Alt + Q 摘录　·　Ctrl + Alt + A 图片取字",
               size=8, fg=MUTED).pack(anchor="w", pady=(1, 0))

        right = tk.Frame(inner, bg=SURFACE)
        right.pack(side="right")

        self.pause_button = None
        if self.on_pause is not None:
            self.pause_button = ttk.Button(right, style="Ghost.TButton", width=9,
                                           command=self._toggle_pause)
            self.pause_button.pack(side="right", padx=(6, 0))
        if self.is_paused is not None:
            status = tk.Frame(right, bg=SURFACE)
            status.pack(side="right", padx=(10, 4))
            self.status_dot = tk.Label(status, text="●", bg=SURFACE, fg=OK,
                                       font=(FONT, 9))
            self.status_dot.pack(side="left", padx=(0, 4))
            tk.Label(status, textvariable=self.monitor_var, bg=SURFACE, fg=MUTED,
                     font=(FONT, 9)).pack(side="left")

        self.knowledge_button = ttk.Button(
            right, text="知识库", style="Secondary.TButton", width=7,
            command=self._toggle_knowledge,
        )
        self.knowledge_button.pack(side="right", padx=(6, 0))

        self.image_button = tk.Menubutton(
            right, text="图片取字 ▾", bg=ACCENT, fg="#ffffff",
            activebackground=ACCENT_DARK, activeforeground="#ffffff",
            bd=0, relief="flat", padx=14, pady=7, cursor="hand2",
            font=(FONT, 10, "bold"),
        )
        self.image_button.pack(side="right", padx=(10, 0))
        menu = tk.Menu(self.image_button, tearoff=0, bd=0,
                       activeborderwidth=0, bg=SURFACE, fg=TEXT,
                       activebackground=ACCENT_SOFT, activeforeground=TEXT,
                       font=(FONT, 10), relief="flat")
        menu.add_command(label="截取屏幕区域…        Ctrl + Alt + A",
                         command=lambda: self._start_image("region"))
        menu.add_command(label="识别剪贴板图片",
                         command=lambda: self._start_image("clipboard"))
        menu.add_command(label="识别图片文件…",
                         command=lambda: self._start_image("file"))
        self.image_menu = menu
        self.image_button.configure(menu=menu)
        if not ocr.available():
            self.image_button.configure(state="disabled", bg="#a9bdf0")
            menu.add_separator()
            menu.add_command(label="未安装识别组件：pip install rapidocr-onnxruntime",
                             state="disabled")

    # -- 工具条 -----------------------------------------------------------
    def _build_toolbar(self):
        card = _card(self.win, fill="x", padx=14, pady=(10, 0))
        inner = tk.Frame(card, bg=SURFACE)
        inner.pack(fill="x", padx=12, pady=10)

        search_row = tk.Frame(inner, bg=SURFACE)
        search_row.pack(fill="x")
        _label(search_row, "搜索", size=9, fg=MUTED).pack(side="left", padx=(0, 8))
        self.search_entry = ttk.Entry(search_row, textvariable=self.kw,
                                      style="Search.TEntry")
        self.search_entry.pack(side="left", fill="x", expand=True)
        self.search_entry.bind("<Return>", lambda event: self.do_search())
        ttk.Button(search_row, text="搜索", style="Secondary.TButton",
                   command=self.do_search).pack(side="left", padx=(8, 4))
        ttk.Button(search_row, text="清除", style="Ghost.TButton",
                   command=self.show_recent).pack(side="left")

        folder_row = tk.Frame(inner, bg=SURFACE)
        folder_row.pack(fill="x", pady=(8, 0))
        _label(folder_row, "保存到", size=9, fg=MUTED).pack(side="left", padx=(0, 8))
        self.open_folder_button = ttk.Button(
            folder_row, text="打开目录", style="Card.TButton",
            command=self._open_folder)
        self.open_folder_button.pack(side="right")
        ttk.Button(folder_row, text="更改目录", style="Card.TButton",
                   command=self._change_folder).pack(side="right", padx=(0, 2))
        location_entry = ttk.Entry(folder_row, textvariable=self.location_var,
                                   style="Path.TEntry", state="readonly")
        location_entry.pack(side="left", fill="x", expand=True)

    # -- 主体 -------------------------------------------------------------
    def _build_workspace(self):
        self._group_bar = tk.Frame(self.win, bg=BG)
        self._group_bar.pack(fill="x", padx=16, pady=(8, 0))
        _label(self._group_bar, textvariable=self.group_var, size=9, bg=BG,
               fg=MUTED).pack(side="left")
        ttk.Button(self._group_bar, text="清除分组", style="Ghost.TButton",
                   command=self._clear_group).pack(side="left", padx=(8, 0))
        self._group_bar.pack_forget()

        self._workspace_frame = tk.Frame(self.win, bg=BG)
        self._workspace_frame.pack(side="top", fill="both", expand=True,
                                   padx=14, pady=(10, 0))
        self._workspace_frame.columnconfigure(1, weight=1)
        self._workspace_frame.rowconfigure(0, weight=1)
        self.knowledge = KnowledgePane(self._workspace_frame, self._select_group)

        workspace = ttk.Panedwindow(self._workspace_frame, orient="horizontal",
                                    style="Card.TPanedwindow")
        workspace.grid(row=0, column=1, sticky="nsew", padx=(10, 0))
        listing = _card(workspace)
        detail = _card(workspace)
        workspace.add(listing, weight=4)
        workspace.add(detail, weight=5)

        # 左：摘录列表
        list_head = tk.Frame(listing, bg=SURFACE)
        list_head.pack(fill="x", padx=14, pady=(12, 8))
        _label(list_head, "摘录列表", size=11, bold=True).pack(side="left")
        _label(list_head, textvariable=self.count_var, size=9, fg=MUTED).pack(
            side="right")

        list_body = tk.Frame(listing, bg=SURFACE)
        list_body.pack(fill="both", expand=True, padx=6, pady=(0, 8))
        cols = ("time", "src", "sum")
        self.tree = ttk.Treeview(
            list_body, columns=cols, show="headings", selectmode="browse",
            style="QuickNote.Treeview")
        for name, title, width, minwidth, stretch in (
            ("time", "时间", 92, 80, False),
            ("src", "应用", 78, 54, False),
            ("sum", "摘要", 200, 80, True),
        ):
            self.tree.heading(name, text=title)
            self.tree.column(name, width=width, minwidth=minwidth, stretch=stretch)
        tree_scroll = ttk.Scrollbar(list_body, orient="vertical", command=self.tree.yview,
                                    style="Slim.Vertical.TScrollbar")
        tree_scroll.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=tree_scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._sync_detail)
        self.tree.bind("<Double-1>", self._focus_preview)
        self.tree.bind("<Return>", self._focus_preview)

        # 右：摘录原文
        detail_head = tk.Frame(detail, bg=SURFACE)
        detail_head.pack(fill="x", padx=14, pady=(12, 2))
        _label(detail_head, "摘录原文", size=11, bold=True).pack(side="left")
        _label(detail_head, textvariable=self.time_var, size=9, fg=MUTED).pack(
            side="right")
        self.source_label = _label(detail, textvariable=self.source_var, size=9,
                                   fg=MUTED, anchor="w", justify="left")
        self.source_label.pack(fill="x", padx=14, pady=(0, 8))
        detail.bind("<Configure>", lambda event: self.source_label.configure(
            wraplength=max(140, event.width - 36)))

        body = tk.Frame(detail, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.preview = tk.Text(
            body, state="disabled", wrap="word", width=30, height=9, bd=0,
            highlightthickness=0, bg=SOFT, fg=TEXT, padx=14, pady=12,
            font=(FONT, 11), spacing1=3, spacing3=4,
            selectbackground=ACCENT_SOFT, selectforeground=TEXT,
            insertbackground=ACCENT,
        )
        body_scroll = ttk.Scrollbar(body, orient="vertical", command=self.preview.yview,
                                    style="Slim.Vertical.TScrollbar")
        body_scroll.pack(side="right", fill="y")
        self.preview.configure(yscrollcommand=body_scroll.set)
        self.preview.pack(side="left", fill="both", expand=True)

    # -- 底部 -------------------------------------------------------------
    def _build_footer(self):
        footer = tk.Frame(self.win, bg=BG)
        footer.pack(side="bottom", fill="x", padx=16, pady=(8, 12))
        self.notice = _label(footer, textvariable=self.notice_var, size=9, bg=BG,
                             fg=MUTED, anchor="w", justify="left")
        self.notice.pack(side="left", fill="x", expand=True)
        footer.bind("<Configure>", lambda event: self.notice.configure(
            wraplength=max(160, event.width - 240)))
        self.copy_button = ttk.Button(footer, text="复制原文", style="Secondary.TButton",
                                      command=self._copy)
        self.copy_button.pack(side="right")
        self.delete_button = ttk.Button(footer, text="删除", style="Danger.TButton",
                                        command=self._delete)
        self.delete_button.pack(side="right", padx=(0, 8))

    # -- 图片取字 ---------------------------------------------------------
    def _start_image(self, mode):
        start_image_capture(self.win, self.cfg, self.notify, self.on_saved, mode)

    # -- 知识库 -----------------------------------------------------------
    def _toggle_knowledge(self):
        self._knowledge_open = not self._knowledge_open
        if self._knowledge_open:
            self.knowledge.grid(row=0, column=0, sticky="ns")
            self.knowledge_button.configure(text="收起")
            self._refresh_knowledge()
        else:
            self.knowledge.grid_remove()
            self.knowledge_button.configure(text="知识库")

    def _refresh_knowledge(self):
        if not self._knowledge_open:
            return
        try:
            summary = storage.knowledge_summary()
        except sqlite3.Error:
            self.knowledge.message.set("暂时无法读取统计，请稍后重试。")
            return
        self.knowledge.refresh(summary, self._group)

    def _select_group(self, kind, value):
        if self._group == (kind, value):
            return
        self._group = (kind, value)
        label = next(label for key, label, _ in KnowledgePane.GROUPS if key == kind)
        self.group_var.set(f"{label} · {value}")
        self._group_bar.pack(fill="x", padx=16, pady=(8, 0), before=self._workspace_frame)
        self.notice_var.set("")
        self.refresh()

    def _clear_group(self, *, refresh=True):
        self._group = None
        self.group_var.set("")
        self._group_bar.pack_forget()
        if refresh:
            self.notice_var.set("")
            self.refresh()

    # -- 搜索与列表 -------------------------------------------------------
    def _focus_search(self, event=None):
        self.search_entry.focus_set()
        self.search_entry.selection_range(0, "end")
        return "break"

    def _focus_preview(self, event=None):
        if self._selected_id() is not None:
            self.preview.focus_set()
        return "break"

    def _selected_id(self):
        selected = self.tree.selection()
        return int(selected[0]) if selected else None

    def show_recent(self):
        self.kw.set("")
        self.do_search()

    def do_search(self):
        self._query = self.kw.get().strip()
        self.notice_var.set("")
        self.refresh()

    def refresh(self):
        """按正在使用的筛选刷新，并保留仍在列表中的选中项。"""
        try:
            if self._group:
                rows = storage.knowledge_notes(*self._group, keyword=self._query)
            else:
                rows = storage.search_notes(self._query) if self._query else storage.recent_notes()
        except sqlite3.Error:
            self.notice_var.set("暂时无法读取摘录，请稍后重试。")
            return
        self._fill(rows, selected_id=self._selected_id())
        self._refresh_knowledge()

    def show_note(self, note_id):
        """点击保存提示时定位对应笔记。"""
        try:
            note = storage.get_note(note_id)
        except sqlite3.Error:
            self.notice_var.set("暂时无法读取这条摘录，请稍后重试。")
            return False
        if note is None:
            self.notice_var.set("暂时找不到这条摘录，可以在保存目录中查看 Markdown 文件。")
            return False
        item = str(note_id)
        if not self.tree.exists(item):
            try:
                rows = storage.recent_notes()
            except sqlite3.Error:
                self.notice_var.set("暂时无法读取摘录，请稍后重试。")
                return False
            self._query = ""
            self.kw.set("")
            self._clear_group(refresh=False)
            self._refresh_knowledge()
            if all(row["id"] != note_id for row in rows):
                rows.insert(0, note)
            self._fill(rows, selected_id=note_id)
        self._rows[note_id] = note
        self.tree.selection_set(item)
        self.tree.focus(item)
        self.tree.see(item)
        self.notice_var.set("")
        self._sync_detail()
        return True

    def _fill(self, rows, selected_id=None):
        previous_view = self.tree.yview()[0]
        children = self.tree.get_children()
        if children:
            self.tree.delete(*children)
        self._rows = {row["id"]: row for row in rows}
        for note in rows:
            summary = self._ellipsize(" ".join(note["text"].split()),
                                      max(60, int(self.tree.column("sum", "width")) - 18))
            self.tree.insert(
                "", "end", iid=str(note["id"]),
                values=(note["ts"][5:16], note["proc"], summary),
            )
        self.count_var.set(f"共 {len(rows)} 条" if rows else "还没有摘录")
        if rows:
            keep_selection = selected_id in self._rows
            target = selected_id if keep_selection else rows[0]["id"]
            self.tree.selection_set(str(target))
            self.tree.focus(str(target))
            if keep_selection:
                self.tree.yview_moveto(previous_view)
                self.tree.see(str(target))
        self._sync_detail()

    def _ellipsize(self, text, pixels):
        font = tkfont.Font(font=(FONT, 10))
        if font.measure(text) <= pixels:
            return text
        limit = max(0, pixels - font.measure("…"))
        low, high = 0, len(text)
        while low < high:
            mid = (low + high + 1) // 2
            if font.measure(text[:mid]) <= limit:
                low = mid
            else:
                high = mid - 1
        return text[:low].rstrip() + "…"

    def _sync_detail(self, event=None):
        note = self._rows.get(self._selected_id())
        state = "normal" if note else "disabled"
        self.copy_button.configure(state=state)
        self.delete_button.configure(state=state)
        if note is not None and note == self._previewed_note:
            return
        self._previewed_note = note
        if note:
            self.time_var.set(note["ts"][:16])
            source = " / ".join(part for part in (note["proc"], note["title"]) if part)
            self.source_var.set(source or "来源未记录")
            body = note["text"]
        else:
            self.time_var.set("")
            self.source_var.set("")
            if self._query:
                body = "没有符合搜索条件的摘录。可以更换或清除搜索词。"
            elif self._group:
                body = "这个分组暂时没有摘录。可以清除分组查看全部。"
            else:
                body = ("在阅读窗口选中文字，按 Ctrl + Alt + Q 收进今天；\n"
                        "截图后按 Ctrl + Alt + A，识别结果会填进新窗口。")
        self.preview.configure(state="normal")
        self.preview.delete("1.0", "end")
        self.preview.insert("1.0", body)
        self.preview.configure(state="disabled")

    # -- 状态与动作 -------------------------------------------------------
    def update_status(self):
        directory = self.cfg.get("save_dir", "")
        available = os.path.isdir(directory)
        self.location_var.set(directory or "未设置")
        self.open_folder_button.configure(state="normal" if available else "disabled")
        if self.is_paused is not None:
            paused = self.is_paused()
            self.monitor_var.set("已暂停" if paused else "监听中")
            self.status_dot.configure(fg="#b08a2e" if paused else OK)
            if self.pause_button is not None:
                self.pause_button.configure(text="恢复监听" if paused else "暂停监听")
        if directory and not available:
            self.notice_var.set("保存目录不可用。请选择新的保存目录。")

    def _toggle_pause(self):
        if self.on_pause is not None:
            self.on_pause()
        self.update_status()

    def _open_folder(self):
        directory = self.cfg.get("save_dir", "")
        if not os.path.isdir(directory):
            self.update_status()
            return
        try:
            os.startfile(directory)
        except OSError:
            self.notice_var.set("无法打开保存目录，请检查目录是否可用。")
        self.update_status()

    def _change_folder(self):
        current = self.cfg.get("save_dir", "")
        choice = filedialog.askdirectory(
            parent=self.win, title="选择新的保存目录",
            initialdir=current if os.path.isdir(current) else os.path.expanduser("~"),
            mustexist=True,
        )
        if not choice:
            return
        directory = os.path.abspath(choice)
        try:
            config.save_config({**self.cfg, "save_dir": directory})
        except OSError:
            self.notice_var.set("保存目录设置失败，请稍后重试。")
            return
        self.cfg["save_dir"] = directory
        self.update_status()
        self.notice_var.set("保存目录已更新。已有笔记保留在原目录。")

    def _copy(self):
        note = self._rows.get(self._selected_id())
        if note:
            copied = capture.write_clipboard_text(note["text"])
            self.notice_var.set("原文已复制。" if copied else
                                "复制失败。请稍后重试，或选中右侧原文手动复制。")

    def _delete(self):
        note_id = self._selected_id()
        if note_id is None or not messagebox.askyesno(
            "删除摘录", "删除这条摘录及 Markdown 中对应的原文？", parent=self.win
        ):
            return
        try:
            removed = storage.delete_note(note_id)
        except (OSError, sqlite3.Error):
            self.notice_var.set("删除失败。请检查保存目录和文件是否可用。")
            return
        self.refresh()
        self.notice_var.set("摘录已删除。" if removed else
                            "删除未完成。请核对 Markdown 文件中的对应摘录。")

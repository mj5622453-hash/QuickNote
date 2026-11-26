"""区域截图：铺一层半透明遮罩，拖选一块屏幕区域，返回 PIL 图片。"""
import ctypes
import time
import tkinter as tk

from PIL import ImageGrab

_MASK = "#0b1220"
_LINE = "#4da3ff"


def _virtual_screen(root):
    """返回虚拟桌面（含副屏、负坐标）的左上角与宽高。"""
    try:
        metrics = ctypes.windll.user32.GetSystemMetrics
        x, y, width, height = metrics(76), metrics(77), metrics(78), metrics(79)
        if width > 1 and height > 1:
            return x, y, width, height
    except Exception:
        pass
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def _dpi_scale(root):
    """Tk 用逻辑像素、抓屏用物理像素时，两类坐标之间差一个缩放比。"""
    try:
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        hdc = user32.GetDC(0)
        try:
            physical = gdi32.GetDeviceCaps(hdc, 118)  # DESKTOPHORZRES：物理宽度
        finally:
            user32.ReleaseDC(0, hdc)
        logical = root.winfo_screenwidth()
        if physical > 1 and logical > 1:
            ratio = physical / logical
            if abs(ratio - 1.0) > 0.01:
                return ratio
    except Exception:
        pass
    return 1.0


class SnipOverlay:
    """全屏拖选。选中后回调 on_done(image)；按 Esc 或右键走 on_cancel。"""

    def __init__(self, root, on_done, on_cancel=None):
        self.root = root
        self.on_done = on_done
        self.on_cancel = on_cancel
        self.origin = _virtual_screen(root)
        self.scale = _dpi_scale(root)
        self.start = None
        self.rect = None
        self.size_tag = None
        self.done = False

        x, y, width, height = self.origin
        win = tk.Toplevel(root)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        try:
            win.attributes("-alpha", 0.32)
        except tk.TclError:
            pass
        win.configure(bg=_MASK)
        win.geometry(f"{width}x{height}+{x}+{y}")
        self.win = win

        self.canvas = tk.Canvas(win, bg=_MASK, highlightthickness=0, cursor="crosshair")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.create_text(
            width // 2, 34, text="拖拽选择要识别的区域　·　Esc 取消",
            fill="#e8eefc", font=("Microsoft YaHei UI", 11))
        self.canvas.bind("<Button-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Button-3>", lambda _event: self._cancel())
        win.bind("<Escape>", lambda _event: self._cancel())
        win.deiconify()
        try:
            win.grab_set()
        except tk.TclError:
            pass
        win.focus_force()

    # -- 交互 -------------------------------------------------------------
    def _on_press(self, event):
        self.start = (event.x_root, event.y_root)
        if self.rect is not None:
            self.canvas.delete(self.rect)
        self.rect = self.canvas.create_rectangle(
            event.x, event.y, event.x, event.y, outline=_LINE, width=2)
        if self.size_tag is not None:
            self.canvas.delete(self.size_tag)
        self.size_tag = self.canvas.create_text(
            event.x, event.y, text="", fill="#ffffff", anchor="nw",
            font=("Microsoft YaHei UI", 10), state="hidden")

    def _on_drag(self, event):
        if self.start is None or self.rect is None:
            return
        start_x, start_y = self.start
        left, top = min(start_x, event.x_root), min(start_y, event.y_root)
        width, height = abs(event.x_root - start_x), abs(event.y_root - start_y)
        self.canvas.coords(self.rect, left - self.origin[0], top - self.origin[1],
                           left - self.origin[0] + width, top - self.origin[1] + height)
        label = f"{width} x {height}"
        self.canvas.itemconfigure(self.size_tag, text=label, state="normal")
        self.canvas.coords(self.size_tag, left - self.origin[0] + 8,
                           top - self.origin[1] - 26 if top - self.origin[1] > 30
                           else top - self.origin[1] + 8)

    def _on_release(self, event):
        if self.start is None or self.done:
            return
        start_x, start_y = self.start
        left, top = min(start_x, event.x_root), min(start_y, event.y_root)
        width, height = abs(event.x_root - start_x), abs(event.y_root - start_y)
        if width < 6 or height < 6:
            self._cancel()
            return
        self.done = True
        self.win.withdraw()
        self.root.update_idletasks()
        time.sleep(0.09)  # 等遮罩真正从屏幕上撤走，别把自己拍进去
        try:
            box = (round(left * self.scale), round(top * self.scale),
                   round((left + width) * self.scale), round((top + height) * self.scale))
            image = ImageGrab.grab(bbox=box, all_screens=True)
        except Exception:
            image = None
        self._close()
        if image is None:
            self._cancel()
        else:
            self.on_done(image)

    def _cancel(self):
        if self.done:
            return
        self.done = True
        self._close()
        if self.on_cancel is not None:
            self.on_cancel()

    def _close(self):
        try:
            self.win.grab_release()
        except tk.TclError:
            pass
        try:
            self.win.destroy()
        except tk.TclError:
            pass

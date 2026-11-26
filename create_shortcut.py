"""创建桌面快捷方式（绕开 .bat 文件关联问题）。

用法：python create_shortcut.py
- 生成 qn.ico（托盘同款图标）
- 在 Windows 当前桌面创建「随手笔记.lnk」指向当前运行时 + main.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

BASE = os.path.dirname(os.path.abspath(__file__))
ICO = os.path.join(BASE, "qn.ico")
MAIN_PY = os.path.join(BASE, "main.py")


def main():
    # 1. 生成 ico（复用托盘图标）
    import ui
    img = ui.make_icon_image()
    img.save(ICO, sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
    print("icon:", ICO)

    # 2. 桌面快捷方式
    import win32com.client
    shell = win32com.client.Dispatch("WScript.Shell")
    desktop = shell.SpecialFolders("Desktop")
    link = os.path.join(desktop, "随手笔记.lnk")
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.isfile(pyw):
        exe = pyw
    sc = shell.CreateShortCut(link)
    sc.Targetpath = exe
    sc.Arguments = f'"{MAIN_PY}"'
    sc.WorkingDirectory = BASE
    sc.IconLocation = ICO
    sc.Description = "随手笔记 QuickNote - 选中文字按 Ctrl+Alt+Q，松开后保存"
    sc.save()
    print("shortcut:", link)
    print("OK - 双击桌面「随手笔记」图标即可启动")


if __name__ == "__main__":
    main()

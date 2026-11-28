# -*- coding: utf-8 -*-
"""Small Windows system-tray integration for Print Tunnel."""
import os
import sys

APP_KEY = "PrintTunnel"

def _pythonw():
    exe = sys.executable
    folder = os.path.dirname(exe)
    candidate = os.path.join(folder, "pythonw.exe")
    return candidate if os.path.isfile(candidate) else exe

def startup_enabled(script_path):
    if os.name != "nt":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Run",
                            0, winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, APP_KEY + "_" + os.path.splitext(os.path.basename(script_path))[0])
            return bool(value)
    except Exception:
        return False

def set_startup(script_path, enabled):
    if os.name != "nt":
        return False
    import winreg
    name = APP_KEY + "_" + os.path.splitext(os.path.basename(script_path))[0]
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER,
                          r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
        if enabled:
            command = '"%s" "%s" --background' % (_pythonw(), os.path.abspath(script_path))
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, command)
        else:
            try:
                winreg.DeleteValue(key, name)
            except FileNotFoundError:
                pass
    return True

class TrayController:
    def __init__(self, script_path, title, status_callback, open_callback, exit_callback):
        if os.name != "nt":
            raise RuntimeError("System tray mode is supported on Windows.")
        try:
            import pystray
            from PIL import Image, ImageDraw
        except ImportError:
            raise RuntimeError("Install tray requirements: pip install -r requirements.txt")

        self.pystray = pystray
        self.script_path = os.path.abspath(script_path)
        self.title = title
        self.status_callback = status_callback
        self.open_callback = open_callback
        self.exit_callback = exit_callback
        image = Image.new("RGBA", (64, 64), (35, 95, 160, 255))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((11, 13, 53, 43), radius=5, fill=(245, 248, 252, 255))
        draw.rectangle((17, 20, 47, 35), fill=(35, 95, 160, 255))
        draw.rectangle((18, 46, 46, 52), fill=(245, 248, 252, 255))
        draw.rectangle((23, 55, 41, 59), fill=(245, 248, 252, 255))
        self.icon = pystray.Icon(
            "PrintTunnel_" + os.path.basename(self.script_path),
            image,
            title,
            menu=pystray.Menu(
                pystray.MenuItem(lambda item: self._status_label(), None, enabled=False),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Open small status window", self._open),
                pystray.MenuItem("Start with Windows", self._toggle_startup,
                                 checked=lambda item: startup_enabled(self.script_path)),
                pystray.MenuItem("Exit", self._exit)
            )
        )
        self.icon.run_detached()

    def _status_label(self):
        try:
            return str(self.status_callback())[:90]
        except Exception:
            return "Print Tunnel"

    def _open(self, icon, item):
        self.open_callback()

    def _exit(self, icon, item):
        self.exit_callback()

    def _toggle_startup(self, icon, item):
        try:
            set_startup(self.script_path, not startup_enabled(self.script_path))
            self.icon.update_menu()
        except Exception as exc:
            try:
                self.icon.notify(str(exc), "Print Tunnel")
            except Exception:
                pass

    def stop(self):
        try:
            self.icon.stop()
        except Exception:
            pass

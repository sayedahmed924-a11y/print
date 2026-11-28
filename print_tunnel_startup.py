"""Per-user Windows startup helpers for packaged and source runs."""
import os, subprocess, sys

def _pythonw():
    candidate = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return candidate if os.path.isfile(candidate) else sys.executable

def register_current_user_startup(role, script_path):
    if sys.platform != "win32": return False
    import winreg
    if getattr(sys, "frozen", False):
        command = '"{}" --background'.format(sys.executable)
    else:
        command = '"{}" "{}" --background'.format(_pythonw(), os.path.abspath(script_path))
    value_name = "PrintTunnel{}".format(str(role).title())
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, value_name, 0, winreg.REG_SZ, command)
    return True

def start_client_proxy(script_dir):
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if getattr(sys, "frozen", False): command = [sys.executable, "--proxy"]
    else:
        script = os.path.join(script_dir, "print_tunnel_client_proxy.py")
        if not os.path.isfile(script): raise FileNotFoundError("print_tunnel_client_proxy.py was not found")
        command = [_pythonw(), script]
    return subprocess.Popen(command, cwd=script_dir, creationflags=flags, close_fds=True)

"""Print Tunnel client: discovers every Print Tunnel server on the LAN."""
import base64
import json
import platform
import socket
import subprocess
import threading
import time
import tkinter as tk
import queue
import os
import hashlib
import shutil
import sys
from tkinter import messagebox

DISCOVERY_PORT = 9102
SERVER_TIMEOUT = 6.0
PROGRAM_DATA = os.environ.get("PROGRAMDATA", r"C:\ProgramData")
STATE_DIR = os.path.join(PROGRAM_DATA, "PrintTunnel")
CONFIG_DIR = os.path.join(STATE_DIR, "client_configs")

if platform.system() != "Windows":
    raise SystemExit("Print Tunnel Client is supported on Windows only.")


class PrintClientApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Print Tunnel - Client")
        self.root.geometry("720x500")
        self.root.protocol("WM_DELETE_WINDOW", self.hide_window)
        self.servers = {}
        self.servers_lock = threading.Lock()
        self.rows = []
        self.events = queue.Queue()
        self.stop_event = threading.Event()

        tk.Label(root, text="Print Tunnel Client", font=("Arial", 16, "bold")).pack(pady=8)
        self.status = tk.Label(root, text="Searching for all Print Tunnel servers...", bg="#ffc107", pady=8)
        self.status.pack(fill="x", padx=12)
        frame = tk.LabelFrame(root, text="Discovered servers and printers", padx=8, pady=8)
        frame.pack(fill="both", expand=True, padx=12, pady=8)
        self.listbox = tk.Listbox(frame, font=("Arial", 10), height=14)
        self.listbox.pack(fill="both", expand=True)
        self.install_button = tk.Button(
            root, text="Install selected printer in Windows", state="disabled",
            command=self.install_selected, padx=10, pady=8
        )
        self.install_button.pack(fill="x", padx=12, pady=6)
        tk.Button(root, text="Hide to background", command=self.hide_window).pack(pady=4)

        threading.Thread(target=self.discovery_loop, daemon=True).start()
        self.root.after(300, self.refresh_ui)
        self.root.after(2500, self.setup_tray)

    def discovery_loop(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("", DISCOVERY_PORT))
        except OSError as exc:
            self.events.put(("error", f"Cannot listen on UDP/{DISCOVERY_PORT}: {exc}"))
            return
        sock.settimeout(1.0)
        while not self.stop_event.is_set():
            try:
                data, address = sock.recvfrom(65535)
                payload = json.loads(data.decode("utf-8"))
                if payload.get("protocol") != "print-tunnel" or payload.get("version") != 3 or payload.get("secure_transport") != "TLS1.2+":
                    continue
                server_id = payload.get("server_id")
                printers = payload.get("printers", [])
                if not server_id or not isinstance(printers, list):
                    continue
                clean_printers = [
                    p for p in printers
                    if isinstance(p, dict) and p.get("name") and isinstance(p.get("port"), int)
                    and 9200 <= p["port"] <= 9299 and p.get("driver")
                ]
                with self.servers_lock:
                    self.servers[server_id] = {
                        "server_id": server_id,
                        "hostname": str(payload.get("hostname", address[0])),
                        "ip": address[0],
                        "printers": clean_printers,
                        "last_seen": time.time()
                    }
                self.events.put(("changed", None))
            except socket.timeout:
                continue
            except (ValueError, UnicodeDecodeError, OSError):
                continue
        sock.close()

    def refresh_ui(self):
        now = time.time()
        with self.servers_lock:
            expired = [key for key, value in self.servers.items() if now - value["last_seen"] > SERVER_TIMEOUT]
            for key in expired:
                del self.servers[key]
            server_snapshot = list(self.servers.values())
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "error":
                    self.status.configure(text=value, bg="#dc3545", fg="white")
        except queue.Empty:
            pass

        self.rows = []
        self.listbox.delete(0, tk.END)
        for server in sorted(server_snapshot, key=lambda s: (s["hostname"].casefold(), s["ip"])):
            for printer in server["printers"]:
                label = f"{server['hostname']} ({server['ip']})  |  {printer['name']}  |  {printer.get('status', 'Unknown')}  |  Jobs: {printer.get('jobs', '?')}  |  TCP {printer['port']}"
                self.rows.append((server, printer))
                self.listbox.insert(tk.END, label)
        server_count = len(server_snapshot)
        printer_count = len(self.rows)
        self.status.configure(
            text=f"Connected to {server_count} server(s) | {printer_count} printer(s) discovered",
            bg="#198754" if server_count else "#dc3545", fg="white"
        )
        self.install_button.configure(state="normal" if self.rows else "disabled")
        if self.root.winfo_exists():
            self.root.after(1000, self.refresh_ui)

    def install_selected(self):
        selected = self.listbox.curselection()
        if not selected:
            messagebox.showinfo("Print Tunnel", "Select a printer first.")
            return
        server, printer = self.rows[selected[0]]
        queue_name = f"PT-{server['hostname']}-{printer['name']}"
        port_name = f"PT_{server['server_id'][:8]}_{printer['port']}"
        os.makedirs(CONFIG_DIR, exist_ok=True)
        os.makedirs(STATE_DIR, exist_ok=True)
        token_path = os.path.join(STATE_DIR, "client.token")
        ca_path = os.path.join(STATE_DIR, "server.crt")
        if not os.path.isfile(token_path) or not os.path.isfile(ca_path):
            messagebox.showerror(
                "Secure setup required",
                "Before installing a printer, copy server.token as client.token and server.crt "
                "from the print server into C:\\ProgramData\\PrintTunnel on this client. "
                "Protect these files; the token authorizes printing."
            )
            return
        digest = hashlib.sha256(f"{server['server_id']}:{printer['port']}".encode("utf-8")).digest()
        local_port = 10000 + (int.from_bytes(digest[:4], "big") % 40000)
        config = {
            "server_ip": server["ip"],
            "remote_port": printer["port"],
            "local_port": local_port,
            "ca_file": ca_path,
            "queue_name": queue_name[:200],
            "server_id": server["server_id"]
        }
        config_path = os.path.join(CONFIG_DIR, f"{server['server_id']}_{printer['port']}.json")
        with open(config_path, "w", encoding="utf-8") as config_stream:
            json.dump(config, config_stream, ensure_ascii=False, indent=2)
        config_b64 = base64.b64encode(json.dumps(config, ensure_ascii=False).encode("utf-8")).decode("ascii")
        script = r"""
$ErrorActionPreference = 'Stop'
$cfg = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('CONFIG_B64')) | ConvertFrom-Json
$driver = Get-PrinterDriver -Name $cfg.driver -ErrorAction SilentlyContinue
if (-not $driver) {
    throw "Driver '$($cfg.driver)' is not installed on this client. Install the printer manufacturer's Windows driver, then try again."
}
$port = Get-PrinterPort -Name $cfg.port_name -ErrorAction SilentlyContinue
if (-not $port) {
    Add-PrinterPort -Name $cfg.port_name -PrinterHostAddress "127.0.0.1" -PortNumber ([int]$cfg.local_port)
}
$existing = Get-Printer -Name $cfg.queue_name -ErrorAction SilentlyContinue
if ($existing) {
    Set-Printer -Name $cfg.queue_name -PortName $cfg.port_name -DriverName $cfg.driver
} else {
    Add-Printer -Name $cfg.queue_name -PortName $cfg.port_name -DriverName $cfg.driver
}
Write-Output "SUCCESS: $($cfg.queue_name)"
"""
        config["port_name"] = port_name
        config["driver"] = printer["driver"]
        with open(config_path, "w", encoding="utf-8") as config_stream:
            json.dump(config, config_stream, ensure_ascii=False, indent=2)
        install_config = {
            "driver": printer["driver"], "queue_name": queue_name[:200],
            "port_name": port_name, "local_port": local_port
        }
        config_b64 = base64.b64encode(json.dumps(install_config).encode("utf-8")).decode("ascii")
        script = script.replace("CONFIG_B64", config_b64)
        encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
        try:
            import ctypes
            result = ctypes.windll.shell32.ShellExecuteW(
                None, "runas", "powershell.exe",
                f'-NoProfile -ExecutionPolicy Bypass -EncodedCommand {encoded}',
                None, 1
            )
            if result <= 32:
                raise OSError(f"Windows elevation failed (code {result})")
            pythonw = shutil.which("pythonw.exe")
            if not pythonw:
                candidate = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
                pythonw = candidate if os.path.isfile(candidate) else sys.executable
            proxy_script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "print_tunnel_client_proxy.py")
            subprocess.Popen([pythonw, proxy_script], cwd=os.path.dirname(proxy_script), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            messagebox.showinfo(
                "Print Tunnel",
                "The secure local print bridge was started and Windows administrator approval was requested. "
                "The selected printer routes through the encrypted bridge."
            )
        except Exception as exc:
            messagebox.showerror("Installation error", str(exc))

    def setup_tray(self):
        try:
            import pystray
            from PIL import Image, ImageDraw
            icon_image = Image.new("RGB", (64, 64), "#145da0")
            draw = ImageDraw.Draw(icon_image)
            draw.rectangle((13, 9, 50, 38), fill="white", outline="white")
            draw.rectangle((18, 30, 45, 53), fill="#dceeff", outline="white")
            draw.line((22, 43, 41, 43), fill="#145da0", width=3)
            menu = pystray.Menu(
                pystray.MenuItem("Show Print Tunnel", lambda: self.root.after(0, self.show_window), default=True),
                pystray.MenuItem("Exit", lambda: self.root.after(0, self.exit_app))
            )
            self.tray = pystray.Icon("PrintTunnelClient", icon_image, "Print Tunnel Client", menu)
            threading.Thread(target=self.tray.run, daemon=True).start()
        except Exception:
            pass

    def hide_window(self):
        self.root.withdraw()

    def show_window(self):
        self.root.deiconify()
        self.root.lift()

    def exit_app(self):
        self.stop_event.set()
        try:
            if getattr(self, "tray", None):
                self.tray.stop()
        except Exception:
            pass
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    app = PrintClientApp(root)
    root.mainloop()

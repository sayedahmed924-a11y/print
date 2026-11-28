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
import uuid
from tkinter import messagebox
from print_tunnel_client_deployment import build_config, launch_install, refresh_server_endpoint
from print_tunnel_health import ServerHealthMonitor
from print_tunnel_lan_trust import pin_server_credentials, ServerIdentityChangedError
from print_tunnel_startup import register_current_user_startup, start_client_proxy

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
        self.health = ServerHealthMonitor(SERVER_TIMEOUT)
        self.rows = []
        self.events = queue.Queue()
        self.stop_event = threading.Event()
        self.auto_install_pending = set()
        self.auto_install_attempted = set()
        self.auto_install_retry_after = {}
        self.auto_install_failures = {}
        self.auto_install_lock = threading.Lock()
        self.install_queue = queue.Queue()
        self.last_notice = ""
        self.notice_until = 0.0
        self.proxy_process = None
        self.last_proxy_check = 0.0
        try:
            register_current_user_startup("client", __file__)
        except Exception as exc:
            self.events.put(("notice", f"Automatic startup registration unavailable: {exc}"))
        try:
            self.proxy_process = start_client_proxy(os.path.dirname(os.path.abspath(__file__)))
        except Exception as exc:
            self.events.put(("notice", f"Local print bridge could not start: {exc}"))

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
        threading.Thread(target=self.printer_install_worker, daemon=True).start()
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
                certificate = payload.get("server_certificate")
                server_token = payload.get("server_token")
                if not isinstance(certificate, str) or "BEGIN CERTIFICATE" not in certificate:
                    continue
                if not isinstance(server_token, str) or len(server_token) < 32:
                    continue
                try:
                    server_id = str(uuid.UUID(str(server_id)))
                except (ValueError, TypeError, AttributeError):
                    continue
                if not isinstance(printers, list):
                    continue
                clean_printers = [
                    p for p in printers
                    if isinstance(p, dict) and p.get("name") and isinstance(p.get("port"), int)
                    and 9200 <= p["port"] <= 9299 and p.get("driver")
                ]
                try:
                    pin_server_credentials(STATE_DIR, server_id, certificate, server_token)
                except ServerIdentityChangedError as exc:
                    self.events.put(("notice", f"Server identity conflict for {server_id}: {exc}"))
                    continue
                except (ValueError, OSError) as exc:
                    self.events.put(("notice", f"Invalid server credentials from {address[0]}: {exc}"))
                    continue
                seen_at = time.time()
                presence = self.health.seen(server_id, seen_at)
                with self.servers_lock:
                    self.servers[server_id] = {
                        "server_id": server_id,
                        "hostname": str(payload.get("hostname", address[0])),
                        "ip": address[0],
                        "printers": clean_printers,
                        "last_seen": seen_at
                    }
                if presence == "reconnected":
                    self.events.put(("notice", f"Server {payload.get('hostname', address[0])} reconnected."))
                self.events.put(("changed", None))
                self.schedule_auto_install(server_id)
            except socket.timeout:
                continue
            except (ValueError, UnicodeDecodeError, OSError):
                continue
        sock.close()

    def refresh_ui(self):
        now = time.time()
        if now - self.last_proxy_check >= 10.0:
            self.last_proxy_check = now
            if self.proxy_process is None or self.proxy_process.poll() is not None:
                try:
                    self.proxy_process = start_client_proxy(os.path.dirname(os.path.abspath(__file__)))
                except Exception as exc:
                    self.events.put(("notice", f"Local print bridge restart failed: {exc}"))
        expired = self.health.expire(now)
        with self.servers_lock:
            for key in expired:
                old = self.servers.pop(key, None)
                if old:
                    self.events.put(("notice", f"Server {old['hostname']} is offline or unreachable."))
            server_snapshot = list(self.servers.values())
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "error":
                    self.status.configure(text=value, bg="#dc3545", fg="white")
                elif kind == "notice":
                    self.last_notice = value
                    self.notice_until = time.time() + 6.0
        except queue.Empty:
            pass

        self.rows = []
        self.listbox.delete(0, tk.END)
        for server in sorted(server_snapshot, key=lambda s: (s["hostname"].casefold(), s["ip"])):
            for printer in server["printers"]:
                label = f"{server['hostname']} ({server['ip']})  |  ID: {server['server_id']}  |  {printer['name']}  |  Printer ID: {printer.get('printer_id', 'unknown')}  |  {printer.get('status', 'Unknown')}  |  Jobs: {printer.get('jobs', '?')}  |  TCP {printer['port']}"
                self.rows.append((server, printer))
                self.listbox.insert(tk.END, label)
        server_count = len(server_snapshot)
        printer_count = len(self.rows)
        if self.last_notice and time.time() < self.notice_until:
            status_text = self.last_notice
            status_color = "#0d6efd"
        else:
            status_text = f"Connected to {server_count} server(s) | {printer_count} printer(s) discovered"
            status_color = "#198754" if server_count else "#dc3545"
        self.status.configure(text=status_text, bg=status_color, fg="white")
        self.install_button.configure(state="normal" if self.rows else "disabled")
        if self.root.winfo_exists():
            self.root.after(1000, self.refresh_ui)

    def schedule_auto_install(self, server_id):
        """Install only printers belonging to a server with explicitly provisioned credentials."""
        if os.path.exists(os.path.join(STATE_DIR, "auto_install.disabled")):
            return
        with self.servers_lock:
            server = self.servers.get(server_id)
            if not server:
                return
            snapshot = dict(server)
            printers = list(server["printers"])
        credential_dir = os.path.join(STATE_DIR, "servers", server_id)
        if not (
            os.path.isfile(os.path.join(credential_dir, "server.crt"))
            and os.path.isfile(os.path.join(credential_dir, "server.token"))
        ):
            return
        for printer in printers:
            try:
                refresh_server_endpoint(snapshot, printer, CONFIG_DIR)
            except Exception as exc:
                self.events.put(("notice", f"Could not refresh trusted server endpoint: {exc}"))
            key = (server_id, int(printer["port"]))
            with self.auto_install_lock:
                if key in self.auto_install_pending or key in self.auto_install_attempted:
                    continue
                if time.time() < self.auto_install_retry_after.get(key, 0.0):
                    continue
                self.auto_install_pending.add(key)
            self.install_queue.put((snapshot, printer, key))

    def printer_install_worker(self):
        """Serialize first-time queue installation to avoid stacked UAC prompts."""
        while not self.stop_event.is_set():
            try:
                server, printer, key = self.install_queue.get(timeout=1.0)
            except queue.Empty:
                continue
            try:
                self.deploy_printer(server, printer, True, key)
            finally:
                self.install_queue.task_done()
    def deploy_printer(self, server, printer, automatic=False, key=None):
        succeeded = False
        try:
            config = build_config(server, printer, STATE_DIR)
            launch_install(config, CONFIG_DIR, os.path.dirname(os.path.abspath(__file__)))
            succeeded = True
            self.events.put((
                "notice",
                f"Windows installation requested: {config['queue_name']}. Approve the administrator prompt if shown."
            ))
        except Exception as exc:
            self.events.put(("notice", f"Printer deployment skipped/failed: {exc}"))
        finally:
            if key:
                with self.auto_install_lock:
                    self.auto_install_pending.discard(key)
                    if succeeded:
                        self.auto_install_attempted.add(key)
                        self.auto_install_failures.pop(key, None)
                        self.auto_install_retry_after.pop(key, None)
                    else:
                        failures = self.auto_install_failures.get(key, 0) + 1
                        self.auto_install_failures[key] = failures
                        self.auto_install_retry_after[key] = time.time() + min(300, 5 * (2 ** min(failures - 1, 6)))

    def install_selected(self):
        selected = self.listbox.curselection()
        if not selected:
            messagebox.showinfo("Print Tunnel", "Select a printer first.")
            return
        server, printer = self.rows[selected[0]]
        threading.Thread(
            target=self.deploy_printer,
            args=(server, printer, False, None),
            daemon=True
        ).start()
        messagebox.showinfo(
            "Print Tunnel",
            "Printer installation is being prepared. The server must have its own trusted credentials "
            "under C:\\ProgramData\\PrintTunnel\\servers\\<server_id>\\."
        )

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
    # The same EXE also hosts the silent local RAW/TLS bridge process.
    if "--proxy" in sys.argv[1:]:
        from print_tunnel_client_proxy import main as proxy_main
        proxy_main()
    else:
        root = tk.Tk()
        app = PrintClientApp(root)
        if "--background" in sys.argv[1:]:
            root.withdraw()
        root.mainloop()

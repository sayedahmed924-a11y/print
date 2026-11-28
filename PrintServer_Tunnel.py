"""Print Tunnel server: one USB-printer host can serve many LAN clients.

Discovery: UDP/9102. Each printer receives a stable TCP RAW port in 9200-9299.
Run on Windows with the printer installed locally.
"""
import ctypes
import hashlib
import json
import os
import platform
import queue
import socket
import subprocess
import threading
import time
import tkinter as tk
import uuid
import ssl
from print_tunnel_protocol import JobLedger, ensure_token, receive_job, send_ack
from print_tunnel_identity import ensure_server_id, PrinterIdentityStore
from print_tunnel_auth import ClientAuthStore
from print_tunnel_startup import register_current_user_startup
from ctypes import wintypes
from tkinter import scrolledtext

DISCOVERY_PORT = 9102
FIRST_PRINTER_PORT = 9200
PORT_COUNT = 100
CACHE_DIR = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), "PrintTunnel", "jobs")
STATE_DIR = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), "PrintTunnel")
TOKEN_PATH = os.path.join(STATE_DIR, "server.token")
DATABASE_PATH = os.path.join(STATE_DIR, "jobs.sqlite3")
MAX_JOB_BYTES = 1024 * 1024 * 1024
BEACON_INTERVAL = 1.5
PRINTER_REFRESH_INTERVAL = 10.0

if platform.system() != "Windows":
    raise SystemExit("Print Tunnel Server is supported on Windows only.")

os.makedirs(CACHE_DIR, exist_ok=True)


def powershell_json(command):
    wrapped = "$OutputEncoding=[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new(); " + command
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", wrapped],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "PowerShell command failed")
    raw = result.stdout.strip()
    if not raw:
        return []
    data = json.loads(raw)
    return data if isinstance(data, list) else [data]


def stable_port(name, used):
    digest = hashlib.sha256(name.casefold().encode("utf-8")).digest()
    start = int.from_bytes(digest[:4], "big") % PORT_COUNT
    for offset in range(PORT_COUNT):
        candidate = FIRST_PRINTER_PORT + ((start + offset) % PORT_COUNT)
        if candidate not in used:
            used.add(candidate)
            return candidate
    raise RuntimeError("Maximum supported printers per server is 100.")


class DOC_INFO_1(ctypes.Structure):
    _fields_ = [
        ("pDocName", wintypes.LPWSTR),
        ("pOutputFile", wintypes.LPWSTR),
        ("pDatatype", wintypes.LPWSTR),
    ]


class PrintSpooler:
    def __init__(self):
        self.dll = ctypes.WinDLL("winspool.drv", use_last_error=True)
        self.dll.OpenPrinterW.argtypes = [wintypes.LPWSTR, ctypes.POINTER(wintypes.HANDLE), wintypes.LPVOID]
        self.dll.OpenPrinterW.restype = wintypes.BOOL
        self.dll.ClosePrinter.argtypes = [wintypes.HANDLE]
        self.dll.ClosePrinter.restype = wintypes.BOOL
        self.dll.StartDocPrinterW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID]
        self.dll.StartDocPrinterW.restype = wintypes.DWORD
        self.dll.StartPagePrinter.argtypes = [wintypes.HANDLE]
        self.dll.StartPagePrinter.restype = wintypes.BOOL
        self.dll.WritePrinter.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        self.dll.WritePrinter.restype = wintypes.BOOL
        self.dll.EndPagePrinter.argtypes = [wintypes.HANDLE]
        self.dll.EndPagePrinter.restype = wintypes.BOOL
        self.dll.EndDocPrinter.argtypes = [wintypes.HANDLE]
        self.dll.EndDocPrinter.restype = wintypes.BOOL

    def print_raw_file(self, printer_name, path):
        handle = wintypes.HANDLE()
        if not self.dll.OpenPrinterW(printer_name, ctypes.byref(handle), None):
            raise ctypes.WinError(ctypes.get_last_error())
        document_started = False
        page_started = False
        try:
            info = DOC_INFO_1("Print Tunnel network job", None, "RAW")
            job_id = self.dll.StartDocPrinterW(handle, 1, ctypes.byref(info))
            if not job_id:
                raise ctypes.WinError(ctypes.get_last_error())
            document_started = True
            if not self.dll.StartPagePrinter(handle):
                raise ctypes.WinError(ctypes.get_last_error())
            page_started = True
            with open(path, "rb") as stream:
                while True:
                    chunk = stream.read(65536)
                    if not chunk:
                        break
                    buffer = ctypes.create_string_buffer(chunk)
                    written = wintypes.DWORD(0)
                    ok = self.dll.WritePrinter(handle, buffer, len(chunk), ctypes.byref(written))
                    if not ok or written.value != len(chunk):
                        raise ctypes.WinError(ctypes.get_last_error())
        finally:
            if page_started:
                self.dll.EndPagePrinter(handle)
            if document_started:
                self.dll.EndDocPrinter(handle)
            self.dll.ClosePrinter(handle)


class PrintServerApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Print Tunnel - Server")
        self.root.geometry("650x500")
        self.root.protocol("WM_DELETE_WINDOW", self.hide_window)
        try:
            register_current_user_startup("server", __file__)
        except Exception as exc:
            print(f"Print Tunnel startup registration unavailable: {exc}")
        self.hostname = socket.gethostname()
        legacy_server_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{self.hostname}-{uuid.getnode()}"))
        self.server_id = ensure_server_id(STATE_DIR, legacy_server_id)
        self.identity_store = PrinterIdentityStore(os.path.join(STATE_DIR, "identities.sqlite3"))
        self.auth_store = ClientAuthStore(os.path.join(STATE_DIR, "clients.sqlite3"))
        self.events = queue.Queue()
        self.stop_event = threading.Event()
        self.printers = []
        self.printer_ports = {}
        self.queues = {}
        self.listeners = {}
        self.refresh_lock = threading.Lock()
        self.refresh_in_progress = False
        self.printer_snapshot = {}
        self.firewall_configured = False
        self.spooler = PrintSpooler()
        self.token = ensure_token(TOKEN_PATH)
        self.ledger = JobLedger(DATABASE_PATH)
        self.ledger.mark_interrupted()
        self.ssl_context = self.create_tls_context()

        tk.Label(root, text="Print Tunnel Server", font=("Arial", 16, "bold")).pack(pady=8)
        self.status = tk.Label(root, text="Starting printer discovery...", bg="#ffc107", pady=8)
        self.status.pack(fill="x", padx=12)
        self.printer_list = tk.Listbox(root, height=9, font=("Arial", 10))
        self.printer_list.pack(fill="both", expand=True, padx=12, pady=8)
        self.log_box = scrolledtext.ScrolledText(root, height=10, state="disabled")
        self.log_box.pack(fill="both", expand=True, padx=12, pady=8)
        tk.Button(root, text="Hide to background", command=self.hide_window).pack(pady=4)

        threading.Thread(target=self.refresh_printers, daemon=True).start()
        threading.Thread(target=self.broadcast_loop, daemon=True).start()
        threading.Thread(target=self.ui_event_loop, daemon=True).start()
        self.root.after(1000, self.drain_events)
        self.root.after(2500, self.setup_tray)
        self.root.after(int(PRINTER_REFRESH_INTERVAL * 1000), self.schedule_printer_refresh)

    def create_tls_context(self):
        cert_path = os.path.join(STATE_DIR, "server.crt")
        key_path = os.path.join(STATE_DIR, "server.key")
        if not (os.path.isfile(cert_path) and os.path.isfile(key_path)):
            try:
                from cryptography import x509
                from cryptography.x509.oid import NameOID
                from cryptography.hazmat.primitives import hashes, serialization
                from cryptography.hazmat.primitives.asymmetric import rsa
                from datetime import datetime, timedelta, timezone
                from ipaddress import ip_address
                private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
                subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, self.hostname)])
                sans = [x509.DNSName(self.hostname)]
                try:
                    sans.append(x509.IPAddress(ip_address(socket.gethostbyname(self.hostname))))
                except Exception:
                    pass
                now = datetime.now(timezone.utc)
                certificate = (
                    x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
                    .public_key(private_key.public_key()).serial_number(x509.random_serial_number())
                    .not_valid_before(now - timedelta(minutes=5))
                    .not_valid_after(now + timedelta(days=825))
                    .add_extension(x509.SubjectAlternativeName(sans), critical=False)
                    .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                    .sign(private_key, hashes.SHA256())
                )
                with open(key_path, "wb") as stream:
                    stream.write(private_key.private_bytes(
                        serialization.Encoding.PEM,
                        serialization.PrivateFormat.TraditionalOpenSSL,
                        serialization.NoEncryption()
                    ))
                with open(cert_path, "wb") as stream:
                    stream.write(certificate.public_bytes(serialization.Encoding.PEM))
                try:
                    os.chmod(key_path, 0o600)
                except OSError:
                    pass
            except Exception as exc:
                raise RuntimeError("Could not create TLS certificate. Install cryptography from requirements.txt: " + str(exc))
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(certfile=cert_path, keyfile=key_path)
        # Zero-touch LAN mode: clients trust the server certificate from discovery.
        # Every device able to reach this private LAN service is intentionally allowed.
        context.verify_mode = ssl.CERT_NONE
        return context

    def log(self, message):
        self.events.put(("log", f"[{time.strftime('%H:%M:%S')}] {message}"))

    def schedule_printer_refresh(self):
        if not self.stop_event.is_set() and not self.refresh_in_progress:
            self.refresh_in_progress = True
            threading.Thread(target=self.refresh_printers, daemon=True).start()
        if not self.stop_event.is_set() and self.root.winfo_exists():
            self.root.after(int(PRINTER_REFRESH_INTERVAL * 1000), self.schedule_printer_refresh)

    def refresh_printers(self):
        if not self.refresh_lock.acquire(blocking=False):
            self.refresh_in_progress = False
            return
        try:
            items = powershell_json("Get-Printer | Select-Object Name,DriverName,PrinterStatus,JobCount,WorkOffline | ConvertTo-Json -Compress")
            items = [p for p in items if p.get("Name") and p.get("DriverName")]
            used = set(self.printer_ports.values())
            current = []
            for item in sorted(items, key=lambda x: x["Name"].casefold()):
                name = item["Name"]
                if name in self.printer_ports:
                    port = self.printer_ports[name]
                else:
                    port = stable_port(name, used)
                    self.printer_ports[name] = port
                status_code = item.get("PrinterStatus")
                status_map = {
                    0: "Normal", 1: "Paused", 2: "Error", 3: "Pending deletion",
                    4: "Paper jam", 5: "Paper out", 6: "Manual feed",
                    7: "Paper problem", 8: "Offline", 9: "I/O active",
                    10: "Busy", 11: "Printing", 12: "Output bin full",
                    13: "Not available", 14: "Waiting", 15: "Processing",
                    16: "Initializing", 17: "Warming up", 18: "Toner low",
                    19: "No toner", 20: "Page punt", 21: "User intervention",
                    22: "Out of memory", 23: "Door open", 24: "Server unknown",
                    25: "Power save"
                }
                status = "Offline" if item.get("WorkOffline") else status_map.get(
                    status_code, str(status_code or "Unknown")
                )
                identity = self.identity_store.identify(name)
                entry = {
                    "name": name, "printer_id": identity["printer_id"],
                    "identity_type": identity["identity_type"],
                    "driver": item["DriverName"], "port": port,
                    "status": status, "jobs": int(item.get("JobCount") or 0)
                }
                previous = self.printer_snapshot.get(name)
                if previous and (previous["status"] != status or previous["jobs"] != entry["jobs"]):
                    self.log(f"Printer [{name}] changed: {previous['status']} -> {status}; queued jobs: {entry['jobs']}.")
                elif not previous:
                    self.log(f"Printer [{name}] became available to Print Tunnel ({status}).")
                current.append(entry)
                if port not in self.queues:
                    self.queues[port] = queue.Queue()
                    # Recover complete jobs left on disk after an unexpected shutdown.
                    prefix = f"{port}_"
                    for job_id, job_port, _name, _path, _status in self.ledger.pending():
                        if job_port == port:
                            self.queues[port].put(job_id)
                    threading.Thread(target=self.print_worker, args=(entry,), daemon=True).start()
                    threading.Thread(target=self.tcp_listener, args=(entry,), daemon=True).start()
            self.printers = current
            self.printer_snapshot = {p["name"]: dict(p) for p in current}
            self.events.put(("printers", None))
            self.log(f"Detected {len(self.printers)} installed printer(s).")
            if not self.firewall_configured:
                self.firewall_configured = self.open_firewall()
        except Exception as exc:
            self.log(f"Printer detection failed: {exc}")
            self.events.put(("status", "Printer scan failed - check Windows Print Spooler"))
        finally:
            self.refresh_in_progress = False
            self.refresh_lock.release()

    def open_firewall(self):
        command = (
            'netsh advfirewall firewall add rule name="PrintTunnel Discovery" '
            'dir=in action=allow protocol=UDP localport=9102 profile=private'
        )
        discovery = subprocess.run(command, shell=True, capture_output=True)
        command = (
            'netsh advfirewall firewall add rule name="PrintTunnel Printer Ports" '
            'dir=in action=allow protocol=TCP localport=9200-9299 profile=private'
        )
        printer_ports = subprocess.run(command, shell=True, capture_output=True)
        return discovery.returncode == 0 and printer_ports.returncode == 0

    def broadcast_loop(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        while not self.stop_event.is_set():
            payload = {
                "protocol": "print-tunnel",
                "version": 3,
                "secure_transport": "TLS1.2+",
                "server_id": self.server_id,
                "hostname": self.hostname,
                "printers": self.printers,
                "server_certificate": open(os.path.join(STATE_DIR, "server.crt"), "r", encoding="ascii").read(),
                "server_token": self.token,
                "sent_at": time.time(),
            }
            try:
                sock.sendto(json.dumps(payload, ensure_ascii=False).encode("utf-8"), ("255.255.255.255", DISCOVERY_PORT))
            except OSError as exc:
                self.log(f"Discovery broadcast error: {exc}")
            self.stop_event.wait(BEACON_INTERVAL)
        sock.close()

    def tcp_listener(self, printer):
        port = printer["port"]
        while not self.stop_event.is_set():
            server = None
            try:
                server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                server.bind(("0.0.0.0", port))
                server.listen(32)
                server.settimeout(1.0)
                self.log(f"Listening for [{printer['name']}] on TCP/{port}.")
                while not self.stop_event.is_set():
                    try:
                        conn, address = server.accept()
                    except socket.timeout:
                        continue
                    threading.Thread(target=self.receive_job, args=(conn, address, printer), daemon=True).start()
            except OSError as exc:
                self.log(f"Port {port} listener restarting: {exc}")
                self.stop_event.wait(2)
            finally:
                if server:
                    server.close()

    def receive_job(self, conn, address, printer):
        try:
            with conn:
                conn.settimeout(120)
                with self.ssl_context.wrap_socket(conn, server_side=True) as secure:
                    peer_certificate = secure.getpeercert(binary_form=True)
                    # No client certificate is required in zero-touch LAN mode.
                    result = receive_job(
                        secure, self.token, self.ledger, CACHE_DIR, printer,
                        self.auth_store if peer_certificate else None, peer_certificate
                    )
                    if not result["duplicate"] and result["status"] == "RECEIVED":
                        self.queues[printer["port"]].put(result["job_id"])
                    send_ack(secure, result)
                    self.log(
                        f"Authenticated job {result['job_id']} from {address[0]}: "
                        f"{result['status']} for [{printer['name']}]."
                    )
        except Exception as exc:
            self.log(f"Secure receive failed for [{printer['name']}] from {address[0]}: {exc}")

    def print_worker(self, printer):
        work_queue = self.queues[printer["port"]]
        while not self.stop_event.is_set():
            try:
                job_id = work_queue.get(timeout=1)
            except queue.Empty:
                continue
            try:
                rows = [row for row in self.ledger.pending() if row[0] == job_id]
                if not rows:
                    continue
                _, _, _, path, _ = rows[0]
                self.ledger.update(job_id, "PRINTING")
                self.spooler.print_raw_file(printer["name"], path)
                self.ledger.update(job_id, "SUBMITTED_TO_WINDOWS")
                self.log(f"Job {job_id} submitted to Windows spooler for [{printer['name']}].")
                try:
                    os.remove(path)
                except OSError:
                    pass
            except Exception as exc:
                self.ledger.update(job_id, "NEEDS_REVIEW", str(exc))
                self.log(f"Job {job_id} needs review for [{printer['name']}]: {exc}")
            finally:
                work_queue.task_done()

    def ui_event_loop(self):
        while not self.stop_event.is_set():
            self.stop_event.wait(0.25)

    def drain_events(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "log":
                    self.log_box.configure(state="normal")
                    self.log_box.insert(tk.END, value + "\n")
                    self.log_box.see(tk.END)
                    self.log_box.configure(state="disabled")
                elif kind == "printers":
                    self.printer_list.delete(0, tk.END)
                    for p in self.printers:
                        self.printer_list.insert(tk.END, f"{p['name']}  |  Printer ID: {p['printer_id']}  |  {p['status']}  |  Jobs: {p['jobs']}  |  TCP {p['port']}")
                    self.status.configure(text=f"Broadcasting | {len(self.printers)} printer(s)", bg="#198754", fg="white")
                elif kind == "status":
                    self.status.configure(text=value, bg="#dc3545", fg="white")
        except queue.Empty:
            pass
        if self.root.winfo_exists():
            self.root.after(300, self.drain_events)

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
            self.tray = pystray.Icon("PrintTunnelServer", icon_image, "Print Tunnel Server", menu)
            threading.Thread(target=self.tray.run, daemon=True).start()
        except Exception as exc:
            self.log(f"Tray icon unavailable (install requirements.txt): {exc}")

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
    import sys
    root = tk.Tk()
    app = PrintServerApp(root)
    if "--background" in sys.argv[1:]:
        root.withdraw()
    root.mainloop()

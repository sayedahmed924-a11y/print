import ctypes
from ctypes import byref, c_ulong, c_void_p, windll
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import scrolledtext

# 1. Self-Elevate to Administrator
if not windll.shell32.IsUserAnAdmin():
    windll.shell32.ShellExecuteW(
        None, "runas", sys.executable, " ".join(sys.argv), None, 1
    )
    sys.exit(0)

# 2. Prevent Windows from Sleeping while Server is Running
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_AWAYMODE_REQUIRED = 0x00000040
try:
    windll.kernel32.SetThreadExecutionState(
        ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_AWAYMODE_REQUIRED
    )
except Exception:
    pass

# 3. Disable Power Saving on Ethernet Card (Keep LAN alive)
subprocess.run(
    'powershell -Command "Get-NetAdapter | Set-NetAdapterPowerManagement -AllowComputerToTurnOffDevice Disabled -ErrorAction SilentlyContinue" >nul 2>&1',
    shell=True,
)

# 4. Open Firewall Ports and Set Network to Private
subprocess.run(
    'netsh advfirewall firewall add rule name="PrintTunnel" dir=in action=allow protocol=ANY localport=9100-9105 profile=any >nul 2>&1',
    shell=True,
)
subprocess.run(
    'powershell -Command "Set-NetConnectionProfile -NetworkCategory Private -ErrorAction SilentlyContinue" >nul 2>&1',
    shell=True,
)

CACHE_DIR = r"C:\PrintTunnelCache"
if not os.path.exists(CACHE_DIR):
    try:
        os.makedirs(CACHE_DIR)
    except Exception:
        pass

winspool = windll.winspooldrv


class DOC_INFO_1(ctypes.Structure):
    _fields_ = [
        ("pDocName", ctypes.c_wchar_p),
        ("pOutputFile", ctypes.c_wchar_p),
        ("pDatatype", ctypes.c_wchar_p),
    ]


class PrintServerApp:

    def __init__(self, root):
        self.root = root
        self.root.title("Print Tunnel Master Server")
        self.root.geometry("540x480")
        self.root.resizable(False, False)

        self.hostname = socket.gethostname()
        self.printers_list = self.detect_printers()

        tk.Label(
            root, text="Print Tunnel Master Server", font=("Arial", 15, "bold")
        ).pack(pady=8)

        self.status_lamp = tk.Label(
            root,
            text=f"CONNECTED | Broadcasting ({len(self.printers_list)}) Printers",
            font=("Arial", 11, "bold"),
            bg="#198754",
            fg="white",
            pady=8,
        )
        self.status_lamp.pack(fill="x", padx=15, pady=5)

        info_frame = tk.LabelFrame(
            root,
            text=f" Server Hostname: [{self.hostname}] - Active Printers ",
            font=("Arial", 9, "bold"),
            padx=10,
            pady=5,
        )
        info_frame.pack(fill="x", padx=15, pady=5)

        for p in self.printers_list:
            tk.Label(
                info_frame,
                text=f"[PRINTER] {p}",
                font=("Arial", 9, "bold"),
                fg="#0d6efd",
                anchor="w",
            ).pack(fill="x")

        self.log_box = scrolledtext.ScrolledText(
            root, width=62, height=13, state="disabled"
        )
        self.log_box.pack(pady=8)

        self.log("Server initialized. Firewall unlocked. Sleep prevention active.")

        threading.Thread(target=self.broadcast_beacon, daemon=True).start()
        threading.Thread(target=self.tunnel_engine, daemon=True).start()

    def log(self, msg):
        self.log_box.config(state="normal")
        self.log_box.insert(tk.END, f"[{time.strftime('%H:%M:%S')}] {msg}\n")
        self.log_box.see(tk.END)
        self.log_box.config(state="disabled")

    def detect_printers(self):
        cmd = 'powershell -Command "Get-Printer | Select-Object -ExpandProperty Name"'
        res = subprocess.run(cmd, shell=True, capture_output=True, text=True)
        printers = [
            line.strip() for line in res.stdout.splitlines() if line.strip()
        ]
        return printers if printers else ["Default_Printer"]

    def broadcast_beacon(self):
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        udp.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        printers_str = ";".join(self.printers_list)
        msg = f"TUNNEL_DATA:{self.hostname}:{printers_str}".encode("utf-8")
        while True:
            try:
                udp.sendto(msg, ("<broadcast>", 9102))
            except Exception:
                pass
            time.sleep(1)

    def purge_busy_state(self, printer_name):
        try:
            h = c_void_p()
            if winspool.OpenPrinterW(printer_name, byref(h), None):
                winspool.SetPrinterW(h, 0, None, 3)  # PRINTER_CONTROL_PURGE
                winspool.ClosePrinter(h)
        except Exception:
            pass

    def tunnel_engine(self):
        default_printer = self.printers_list[0]
        q = queue.Queue()

        def worker():
            while True:
                job_file = q.get()
                self.purge_busy_state(default_printer)
                try:
                    self.log(f"Pumping raw print job to: [{default_printer}]")
                    h = c_void_p()
                    if winspool.OpenPrinterW(
                        default_printer, byref(h), None
                    ):
                        doc = DOC_INFO_1("Tunnel Print Job", None, "RAW")
                        winspool.StartDocPrinterW(h, 1, byref(doc))
                        winspool.StartPagePrinter(h)
                        with open(job_file, "rb") as f:
                            while chunk := f.read(65536):
                                written = c_ulong(0)
                                winspool.WritePrinter(
                                    h, chunk, len(chunk), byref(written)
                                )
                        winspool.EndPagePrinter(h)
                        winspool.EndDocPrinter(h)
                        winspool.ClosePrinter(h)

                        try:
                            os.remove(job_file)
                        except Exception:
                            pass
                        self.log("Print job completed successfully.")
                except Exception as e:
                    self.log(f"Print error: {e}")
                q.task_done()

        threading.Thread(target=worker, daemon=True).start()

        # Resilient Socket Server Loop (Auto-heals upon Wake from Sleep)
        while True:
            try:
                server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                server.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                server.bind(("0.0.0.0", 9100))
                server.listen(15)

                while True:
                    conn, _ = server.accept()
                    conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    path = os.path.join(
                        CACHE_DIR, f"job_{int(time.time()*1000)}.raw"
                    )
                    with open(path, "wb") as f:
                        while True:
                            data = conn.recv(65536)
                            if not data:
                                break
                            f.write(data)
                    conn.close()
                    q.put(path)
            except Exception:
                time.sleep(1)
                continue


if __name__ == "__main__":
    root = tk.Tk()
    app = PrintServerApp(root)
    root.mainloop()
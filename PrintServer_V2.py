# -*- coding: utf-8 -*-
"""Print Tunnel V2 server: per-printer TCP routes and durable receive files."""
import ctypes, json, os, socket, subprocess, threading, time, tkinter as tk
from tkinter import scrolledtext
from ctypes import wintypes

UDP_PORT, TCP_BASE, MAX_PRINTERS = 9102, 9200, 100
CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "PrintTunnelCache")
CHUNK = 65536
spool = ctypes.WinDLL("winspool.drv", use_last_error=True)

class DOC_INFO_1(ctypes.Structure):
    _fields_ = [("pDocName", wintypes.LPWSTR), ("pOutputFile", wintypes.LPWSTR), ("pDatatype", wintypes.LPWSTR)]

def installed_printers():
    try:
        out = subprocess.check_output(["powershell", "-NoProfile", "-Command",
            "Get-WmiObject Win32_Printer | Select-Object -ExpandProperty Name"], stderr=subprocess.STDOUT)
        return [x.strip() for x in out.decode("utf-8", "replace").splitlines() if x.strip()][:MAX_PRINTERS]
    except Exception:
        return []

def spool_raw(name, path):
    handle = wintypes.HANDLE()
    if not spool.OpenPrinterW(name, ctypes.byref(handle), None):
        raise ctypes.WinError(ctypes.get_last_error())
    doc_started = page_started = False
    try:
        doc = DOC_INFO_1("Print Tunnel V2 job", None, "RAW")
        if not spool.StartDocPrinterW(handle, 1, ctypes.byref(doc)):
            raise ctypes.WinError(ctypes.get_last_error())
        doc_started = True
        if not spool.StartPagePrinter(handle):
            raise ctypes.WinError(ctypes.get_last_error())
        page_started = True
        with open(path, "rb") as stream:
            while True:
                data = stream.read(CHUNK)
                if not data:
                    break
                written = wintypes.DWORD(0)
                if not spool.WritePrinter(handle, data, len(data), ctypes.byref(written)):
                    raise ctypes.WinError(ctypes.get_last_error())
                if written.value != len(data):
                    raise IOError("Partial write to Windows spooler")
        spool.EndPagePrinter(handle); page_started = False
        spool.EndDocPrinter(handle); doc_started = False
    finally:
        if page_started: spool.EndPagePrinter(handle)
        if doc_started: spool.AbortPrinter(handle)
        spool.ClosePrinter(handle)

class App:
    def __init__(self, root):
        self.root, self.stop = root, threading.Event()
        self.root.title("Print Tunnel V2 - Server")
        self.root.geometry("650x460")
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.log_queue = __import__("queue").Queue()
        tk.Label(root, text="Print Tunnel V2 | LAN Server", font=("Arial", 14, "bold")).pack(pady=8)
        self.output = scrolledtext.ScrolledText(root, state="disabled")
        self.output.pack(fill="both", expand=True, padx=12, pady=12)
        self.printers = installed_printers()
        if not self.printers: self.log("No Windows printers detected.")
        for i, name in enumerate(self.printers):
            self.log("Route %s -> TCP %d" % (name, TCP_BASE + i))
            threading.Thread(target=self.listener, args=(name, TCP_BASE+i), daemon=True).start()
        threading.Thread(target=self.beacon, daemon=True).start()
        self.root.after(150, self.flush_logs)
        self.log("V2 started. Original V1 files are unchanged.")

    def log(self, msg):
        self.log_queue.put("[%s] %s" % (time.strftime("%H:%M:%S"), msg))

    def flush_logs(self):
        while not self.log_queue.empty():
            msg = self.log_queue.get_nowait()
            self.output.configure(state="normal"); self.output.insert("end", msg + "\n")
            self.output.see("end"); self.output.configure(state="disabled")
        if not self.stop.is_set(): self.root.after(150, self.flush_logs)

    def beacon(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        while not self.stop.is_set():
            try:
                payload = {"protocol": 2, "server": socket.gethostbyname(socket.gethostname()),
                    "printers": [{"name": n, "port": TCP_BASE+i} for i,n in enumerate(self.printers)]}
                sock.sendto(json.dumps(payload).encode("utf-8"), ("255.255.255.255", UDP_PORT))
            except Exception as exc: self.log("Beacon error: %s" % exc)
            self.stop.wait(2)
        sock.close()

    def listener(self, printer, port):
        while not self.stop.is_set():
            sock = None
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind(("0.0.0.0", port)); sock.listen(8); sock.settimeout(1)
                self.log("Listening on %d for %s" % (port, printer))
                while not self.stop.is_set():
                    try: conn, addr = sock.accept()
                    except socket.timeout: continue
                    threading.Thread(target=self.receive, args=(conn,addr,printer), daemon=True).start()
            except Exception as exc:
                self.log("Port %d restarting: %s" % (port, exc)); self.stop.wait(2)
            finally:
                if sock: sock.close()

    def receive(self, conn, addr, printer):
        os.makedirs(CACHE, exist_ok=True)
        jid = "%d_%d" % (int(time.time()*1000), threading.get_ident())
        part, raw = os.path.join(CACHE,jid+".part"), os.path.join(CACHE,jid+".raw")
        total = 0
        try:
            conn.settimeout(90)
            with conn, open(part,"wb") as f:
                while True:
                    block = conn.recv(CHUNK)
                    if not block: break
                    f.write(block); total += len(block)
                f.flush(); os.fsync(f.fileno())
            if total == 0: raise ValueError("Empty print job")
            os.rename(part,raw)
            self.log("Received %d bytes from %s for %s" % (total,addr[0],printer))
            spool_raw(printer,raw)
            os.remove(raw); self.log("Submitted to Windows spooler: %s" % printer)
        except Exception as exc:
            self.log("Job retained for recovery if complete: %s (%s)" % (raw,exc))
            try:
                if os.path.exists(part): os.remove(part)
            except OSError: pass

    def close(self):
        self.stop.set(); self.root.destroy()

if __name__ == "__main__":
    root=tk.Tk(); app=App(root); root.mainloop()

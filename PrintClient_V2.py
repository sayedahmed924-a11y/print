# -*- coding: utf-8 -*-
"""Print Tunnel V2 client: automatic LAN discovery and Windows queue installation."""
import json, socket, subprocess, threading, time, tkinter as tk
from tkinter import messagebox

DISCOVERY_PORT, DISCOVERY_TIMEOUT = 9102, 4

def ps_quote(value):
    return "'" + str(value).replace("'", "''") + "'"

class PrintTunnelClient:
    def __init__(self, root):
        self.root = root
        self.root.title("Print Tunnel V2 - Client")
        self.root.geometry("560x430")
        self.root.minsize(500, 360)
        self.server_ip = self.server_name = None
        self.printers, self.last_seen = [], 0
        self.active_clients = 0
        self.server_host = None
        self.closing = False
        tk.Label(root, text="Print Tunnel V2", font=("Arial", 16, "bold")).pack(pady=10)
        self.status = tk.Label(root, text="Searching for server on the LAN...", bg="#f0ad4e", pady=9)
        self.status.pack(fill="x", padx=14, pady=5)
        frame = tk.LabelFrame(root, text="Shared printers", padx=8, pady=8)
        frame.pack(fill="both", expand=True, padx=14, pady=8)
        self.listbox = tk.Listbox(frame, font=("Arial", 10), height=8)
        self.listbox.pack(fill="both", expand=True)
        self.install_button = tk.Button(root, text="Install selected printer in Windows",
            command=self.install_selected, state="disabled", bg="#0d6efd", fg="white", pady=9)
        self.install_button.pack(fill="x", padx=14, pady=8)
        tk.Label(root, text="Print normally from Word or a browser using Ctrl+P.", fg="#555").pack(pady=3)
        threading.Thread(target=self.discovery_loop, daemon=True).start()
        self.root.after(500, self.refresh_status)

    def discovery_loop(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("", DISCOVERY_PORT))
        sock.settimeout(1)
        while not self.closing:
            try:
                data, address = sock.recvfrom(65535)
                msg = json.loads(data.decode("utf-8"))
                if msg.get("service") != "PRINT_TUNNEL_V2": continue
                items = []
                for p in msg.get("printers", []):
                    try:
                        port = int(p.get("port"))
                        if p.get("name") and 1 <= port <= 65535:
                            items.append({"name": str(p["name"]), "driver": str(p.get("driver", "")), "port": port})
                    except (TypeError, ValueError): pass
                self.server_ip, self.server_name = address[0], msg.get("host", address[0])
                self.server_host = self.server_name
                self.active_clients = int(msg.get("active_clients", 0) or 0)
                self.printers, self.last_seen = items, time.time()
                self.root.after(0, self.update_printers)
            except socket.timeout: pass
            except Exception: pass
        sock.close()

    def update_printers(self):
        self.listbox.delete(0, tk.END)
        for p in self.printers:
            self.listbox.insert(tk.END, "%s | %s" % (p["name"], p["driver"] or "Driver unspecified"))
        if self.printers: self.listbox.selection_set(0)

    def refresh_status(self):
        online = self.last_seen and time.time() - self.last_seen < DISCOVERY_TIMEOUT
        if online:
            self.status.config(text="CONNECTED | %s | %d printer(s) | %d active client(s)" % (self.server_name, len(self.printers), self.active_clients),
                               bg="#198754", fg="white")
            self.install_button.config(state="normal" if self.printers else "disabled")
        else:
            self.status.config(text="SEARCHING / SERVER OFFLINE | automatic reconnection active",
                               bg="#dc3545", fg="white")
            self.install_button.config(state="disabled")
        if not self.closing: self.root.after(500, self.refresh_status)

    def install_selected(self):
        selected = self.listbox.curselection()
        if not selected or not self.server_ip: return
        p = self.printers[selected[0]]
        queue_name, port_name = "Tunnel - " + p["name"], "PrintTunnel_%s_%d" % ((self.server_host or "Server").replace(" ", "_"), p["port"])
        script = [
            "$ErrorActionPreference='Stop'",
            "$ip=%s" % ps_quote(self.server_host or self.server_ip),
            "$portName=%s" % ps_quote(port_name),
            "$queueName=%s" % ps_quote(queue_name),
            "$driver=%s" % ps_quote(p["driver"]),
            "if (-not (Get-PrinterPort -Name $portName -ErrorAction SilentlyContinue)) { Add-PrinterPort -Name $portName -PrinterHostAddress $ip -PortNumber %d }" % p["port"],
            "if (-not (Get-Printer -Name $queueName -ErrorAction SilentlyContinue)) {",
            " if (-not $driver -or -not (Get-PrinterDriver -Name $driver -ErrorAction SilentlyContinue)) { throw ('Install matching printer driver first: ' + $driver) }",
            " Add-Printer -Name $queueName -DriverName $driver -PortName $portName",
            "}",
            "Write-Output ('READY: ' + $queueName)"
        ]
        try:
            result = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                                     "-Command", " ; ".join(script)], capture_output=True, text=True)
            if result.returncode == 0:
                messagebox.showinfo("Print Tunnel", "Printer installed. Select it in Word/browser print dialog.")
            else:
                messagebox.showerror("Installation failed", (result.stderr or result.stdout or "Unknown error")[-1800:])
        except Exception as exc: messagebox.showerror("Print Tunnel", str(exc))

    def close(self):
        self.closing = True
        self.root.destroy()

def main():
    root = tk.Tk()
    app = PrintTunnelClient(root)
    root.protocol("WM_DELETE_WINDOW", app.close)
    root.mainloop()

if __name__ == "__main__": main()

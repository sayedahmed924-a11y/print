import os
import socket
import subprocess
import threading
import time
import tkinter as tk
from tkinter import messagebox


class PrintClientApp:

    def __init__(self, root):
        self.root = root
        self.root.title("Print Tunnel Client")
        self.root.geometry("520x460")
        self.root.resizable(False, False)

        self.server_host = None
        self.last_heartbeat = 0
        self.discovered_printers = []

        tk.Label(
            root, text="Synchronous Print Tunnel Client", font=("Arial", 15, "bold")
        ).pack(pady=8)

        # Real-time Color Lamp Indicator
        self.status_lamp = tk.Label(
            root,
            text="Searching for Server Tunnel over LAN Cable...",
            font=("Arial", 11, "bold"),
            bg="#ffc107",
            fg="black",
            pady=8,
        )
        self.status_lamp.pack(fill="x", padx=15, pady=5)

        list_frame = tk.LabelFrame(
            root,
            text=" Discovered Shared Printers (Select to Install): ",
            font=("Arial", 10, "bold"),
            padx=10,
            pady=5,
        )
        list_frame.pack(fill="both", expand=True, padx=15, pady=5)

        self.printers_box = tk.Listbox(
            list_frame,
            font=("Arial", 10, "bold"),
            height=5,
            selectmode=tk.SINGLE,
        )
        self.printers_box.pack(fill="both", expand=True, pady=5)

        self.btn_install = tk.Button(
            root,
            text="Install Selected Printer to Windows (Enables Ctrl + P)",
            font=("Arial", 11, "bold"),
            bg="#6c757d",
            fg="white",
            padx=10,
            pady=10,
            state="disabled",
            command=self.install_selected_printer,
        )
        self.btn_install.pack(fill="x", padx=15, pady=10)

        threading.Thread(target=self.listen_for_tunnel, daemon=True).start()
        threading.Thread(target=self.connection_watchdog, daemon=True).start()

    def listen_for_tunnel(self):
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        udp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        udp.bind(("", 9102))

        while True:
            try:
                data, _ = udp.recvfrom(2048)
                msg = data.decode("utf-8")
                if msg.startswith("TUNNEL_DATA"):
                    _, host, printers_raw = msg.split(":")
                    self.server_host = host
                    new_printers = printers_raw.split(";")
                    self.last_heartbeat = time.time()

                    if new_printers != self.discovered_printers:
                        self.discovered_printers = new_printers
                        self.printers_box.delete(0, tk.END)
                        for p in self.discovered_printers:
                            self.printers_box.insert(tk.END, f"[PRINTER] {p}")
                        self.printers_box.select_set(0)
            except Exception:
                pass

    def connection_watchdog(self):
        """Monitors heartbeat and updates color indicator in sub-second time"""
        while True:
            # Alive if heartbeat received within last 2.5 seconds
            if (
                time.time() - self.last_heartbeat < 2.5
                and self.server_host is not None
            ):
                self.status_lamp.config(
                    text=f"CONNECTED TO SERVER: [{self.server_host}]",
                    bg="#198754",
                    fg="white",
                )
                if self.printers_box.size() > 0:
                    self.btn_install.config(state="normal", bg="#0d6efd")
            else:
                self.status_lamp.config(
                    text="DISCONNECTED (Check Cable / Server Status)",
                    bg="#dc3545",
                    fg="white",
                )
                self.btn_install.config(state="disabled", bg="#6c757d")
            time.sleep(1)

    def install_selected_printer(self):
        selected = self.printers_box.curselection()
        if not selected or not self.server_host:
            return

        selected_text = (
            self.printers_box.get(selected[0])
            .replace("[PRINTER] ", "")
            .strip()
        )

        ps_cmd = f"""
        Start-Process powershell -Verb RunAs -ArgumentList "-Command", "
        Set-NetConnectionProfile -NetworkCategory Private -ErrorAction SilentlyContinue;
        Add-PrinterPort -Name 'TunnelPort' -PrinterHostAddress '{self.server_host}' -PortNumber 9100 -ErrorAction SilentlyContinue;
        Add-Printer -Name '{selected_text}_Tunnel' -PortName 'TunnelPort' -DriverName 'Generic / Text Only' -ErrorAction SilentlyContinue;
        if (\$LASTEXITCODE -ne 0) {{ Add-Printer -Name '{selected_text}_Tunnel' -PortName 'TunnelPort' -DriverName 'Microsoft PCL6 Class Driver' -ErrorAction SilentlyContinue; }}
        (New-Object -ComObject WScript.Network).SetDefaultPrinter('{selected_text}_Tunnel');
        [System.Windows.Forms.MessageBox]::Show('Printer [{selected_text}_Tunnel] successfully configured and set as default! You can now print directly using Ctrl+P from Word or any Browser.', 'Installation Complete');
        "
        """
        subprocess.Popen(["powershell", "-Command", ps_cmd])


if __name__ == "__main__":
    root = tk.Tk()
    app = PrintClientApp(root)
    root.mainloop()
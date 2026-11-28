# Print Tunnel

Windows LAN printer sharing over a local network. Each USB printer remains attached to its own Windows server computer; multiple clients can discover and use printers from multiple servers.

## Architecture (protocol v2)

- UDP 9102: automatic server discovery and heartbeat.
- TCP 9200-9299: one RAW print endpoint per printer on each server.
- Each server advertises its stable server ID, IP (from the UDP sender), printer name, installed Windows driver name, and dedicated TCP port.
- The client lists printers from every live server and creates a Windows Standard TCP/IP port for the selected printer.
- A separate queue and worker per printer prevents one printer's jobs from being routed to another printer.
- Each printer queue processes jobs sequentially; multiple clients can submit jobs concurrently.
- Temporary job files are written first and renamed only after the full TCP stream is received.

## Requirements

- Windows 10/11 (Windows PowerShell and Windows Print Spooler).
- Python 3.10 or newer.
- The printer must already be installed and working on its server computer.
- The same compatible Windows printer driver must also be installed on each client before adding that printer.
- Install optional tray dependencies: `pip install -r requirements.txt`.

## Run

On the computer connected to the USB printer:

```powershell
python PrintServer_Tunnel.py
```

On each client computer:

```powershell
python PrintClient_Tunnel.py
```

Approve the Windows administrator prompt when installing a printer. The client does not silently replace the Windows default printer.

## Network

Allow UDP 9102 and TCP 9200-9299 on the **Private** Windows Firewall profile. The server attempts to create these firewall rules; if it is not elevated, create them from an Administrator PowerShell window:

```powershell
New-NetFirewallRule -DisplayName "Print Tunnel Discovery" -Direction Inbound -Protocol UDP -LocalPort 9102 -Profile Private -Action Allow
New-NetFirewallRule -DisplayName "Print Tunnel Printer Ports" -Direction Inbound -Protocol TCP -LocalPort 9200-9299 -Profile Private -Action Allow
```

All computers must be on the same broadcast domain/VLAN for UDP broadcast discovery. Across VLANs, configure a DHCP/IP helper or add a future unicast discovery relay.

## Important compatibility and safety notes

- This version transports RAW printer data. It is intended for printers whose installed Windows driver outputs a compatible RAW language (for example, PCL or PostScript). The same vendor/model driver should be installed on the client and server.
- A driver is not copied or installed automatically. If the driver is missing on a client, install it from the printer manufacturer first.
- Discovery is not authentication. Use this only on a trusted private LAN and do not expose these ports to the Internet.
- The server does not purge the Windows print queue and does not force the computer's power/network adapter settings.
- A received job is retained in the server cache if Windows rejects the print submission; review the server log before manually retrying to avoid duplicate output.
- This is an initial multi-server/multi-client transport implementation; validate with the exact printer models and Windows driver packages before production deployment.

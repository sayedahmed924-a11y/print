# Print Tunnel V2

V2 is additive: the original PrintClient_Tunnel.py and PrintServer_Tunnel.py remain unchanged.

## Included
- One server supports multiple independent client PCs simultaneously. Incoming TCP print connections are handled concurrently (up to 64 at once by default); completed jobs are queued centrally and submitted to the Windows Spooler in a controlled order.
- Server logs the source IP for each received job and advertises active-client information in discovery broadcasts.
- Client uses the server hostname for its Windows TCP/IP port where possible, reducing dependence on a changing DHCP address. A DHCP reservation for the server is recommended.
- Automatic UDP LAN discovery; clients learn the server's current IP from the sender address, so DHCP changes are handled without manual IP entry.
- One dedicated RAW TCP listener per installed server printer (ports 9200–9239), preventing the selected printer from being ignored.
- Client printer list refreshes automatically.
- Installs a normal Windows printer queue through a Standard TCP/IP port. Word/browser Ctrl+P and the ordinary Windows print dialog are used.
- Server stages completed incoming jobs on disk and retries failed Windows Spooler submissions.
- Optional system-tray operation for the server (pystray + Pillow).

## Requirements
- Windows 7/10; Python 3.8+ compatible with the specific Windows installation.
- Server: pip install pywin32 pystray pillow
- Client: Python with Tkinter.
- Install the exact printer driver used by the server on each client PC. V2 does not substitute Generic/Text Only, which can damage page layout and graphics.

## Run
Server: python PrintServer_V2.py
Client: python PrintClient_V2.py

## Network
- UDP 9102 discovery broadcast.
- TCP 9200–9239 RAW print data, one port per printer; multiple clients may use these ports concurrently.
- Permit these ports only on a trusted private LAN. Never expose them to the Internet.
- No Windows Printer Sharing is used.

## Limitations and validation
- This is a user-mode TCP bridge, not a custom kernel print monitor. The Windows Standard TCP/IP print port and locally installed printer driver provide normal Windows print rendering.
- Server queues a job durably after the incoming TCP connection closes. A power failure during Windows Spooler submission can leave an uncertain result and may cause a duplicate on retry.
- Windows 7/10, actual printer models, drivers, DHCP changes, sleep/wake and power/network interruptions still need physical testing. Repository changes do not prove hardware validation.
- Tray mode is enabled when pystray and Pillow are installed. Without them, the server stays active in its console.
- The queue folder is beside the server script, so it works when installed on a non-system drive.


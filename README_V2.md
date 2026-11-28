# Print Tunnel V2

V2 is added alongside the original V1 scripts. The original files are not overwritten.

## Architecture
- UDP 9102 advertises a versioned JSON printer list.
- Every physical server printer receives its own TCP listener (9200 onward). Jobs therefore route to the selected printer, not always the first printer.
- The client creates a WMI Standard TCP/IP port with the advertised raw TCP port and a local printer queue.
- The server writes each incoming job to a temporary file, flushes it, then renames it to a complete RAW file before submitting it to the Windows spooler.
- Failed complete jobs remain in PrintTunnelCache for manual recovery.

## Requirements and cautions
- Windows 7 or later, Python 3.8+, and administrator rights for printer installation.
- Install the manufacturer's matching printer driver on every client. Do not use Generic/Text Only for normal Word or browser graphics.
- The server must have the physical printer installed.
- Allow UDP 9102 and TCP 9200-9299 through Windows Firewall on the server.
- Test with a non-critical document first. Printer-driver rendering and RAW language compatibility vary.
- This initial V2 stage does not yet provide encryption, authentication, signed discovery, automatic retry scheduling, or an unattended installer. Use only on a trusted LAN.

## Run
1. Run PrintServer_V2.py on the server as administrator.
2. Install the matching printer driver on each client, then run PrintClient_V2.py as administrator.
3. Select the discovered printer and matching driver.
4. Print from Word or a browser through the normal Windows print dialog (Ctrl+P).

V1 rollback files remain: PrintServer_Tunnel.py and PrintClient_Tunnel.py.

#requires -version 2.0
# Run as Administrator on the print server.
netsh advfirewall firewall delete rule name="Print Tunnel V2 Discovery"
netsh advfirewall firewall delete rule name="Print Tunnel V2 Jobs"
Write-Host "Print Tunnel V2 firewall rules removed."

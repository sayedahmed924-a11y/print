#requires -version 2.0
# Run as Administrator on the print server.
netsh advfirewall firewall delete rule name="Print Tunnel V2 Discovery" | Out-Null
netsh advfirewall firewall delete rule name="Print Tunnel V2 Jobs" | Out-Null
netsh advfirewall firewall delete rule name="Print Tunnel V3 Discovery" | Out-Null
netsh advfirewall firewall delete rule name="Print Tunnel V3 Health and Jobs" | Out-Null
Write-Host "Print Tunnel firewall rules removed."

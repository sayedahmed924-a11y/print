#requires -version 2.0
# Run as Administrator on the print server.
$ErrorActionPreference = "Stop"
netsh advfirewall firewall delete rule name="Print Tunnel V2 Discovery" | Out-Null
netsh advfirewall firewall delete rule name="Print Tunnel V2 Jobs" | Out-Null
netsh advfirewall firewall delete rule name="Print Tunnel V3 Discovery" | Out-Null
netsh advfirewall firewall delete rule name="Print Tunnel V3 Health and Jobs" | Out-Null
netsh advfirewall firewall add rule name="Print Tunnel V3 Discovery" dir=in action=allow protocol=UDP localport=9102 profile=private
if ($LASTEXITCODE -ne 0) { throw "Could not add UDP discovery firewall rule." }
netsh advfirewall firewall add rule name="Print Tunnel V3 Health and Jobs" dir=in action=allow protocol=TCP localport=9199,9200-9299 profile=private
if ($LASTEXITCODE -ne 0) { throw "Could not add TCP health and print firewall rule." }
Write-Host "Print Tunnel V3 firewall rules installed for Private network profile."
Write-Host "Required inbound ports: UDP 9102, TCP 9199 and TCP 9200-9299."

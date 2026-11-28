param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("server", "client")]
    [string]$Role,
    [string]$PythonExe = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$ScriptName = if ($Role -eq "server") { "PrintServer_Tunnel.py" } else { "PrintClient_Tunnel.py" }
$AppScript = Join-Path $Root $ScriptName
if (-not (Test-Path $AppScript)) {
    throw "Application script not found: $AppScript"
}

if ([string]::IsNullOrWhiteSpace($PythonExe)) {
    $PythonW = Get-Command pythonw.exe -ErrorAction SilentlyContinue
    $Python = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($PythonW) { $PythonExe = $PythonW.Source }
    elseif ($Python) { $PythonExe = $Python.Source }
    else { throw "Python was not found. Install Python 3.10+ or pass -PythonExe." }
}
if (-not (Test-Path $PythonExe)) {
    throw "Python executable not found: $PythonExe"
}

$StartupFolder = [Environment]::GetFolderPath("Startup")
$ShortcutPath = Join-Path $StartupFolder ("Print Tunnel " + $Role + ".lnk")
$Shell = New-Object -ComObject WScript.Shell
$Shortcut = $Shell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = $PythonExe
$Shortcut.Arguments = '"' + $AppScript + '"'
$Shortcut.WorkingDirectory = $Root
$Shortcut.Description = "Start Print Tunnel $Role automatically when this Windows user signs in"
$Shortcut.Save()

if ($Role -eq "client") {
    $ProxyScript = Join-Path $Root "print_tunnel_client_proxy.py"
    if (Test-Path $ProxyScript) {
        $ProxyShortcutPath = Join-Path $StartupFolder "Print Tunnel Secure Bridge.lnk"
        $ProxyShortcut = $Shell.CreateShortcut($ProxyShortcutPath)
        $ProxyShortcut.TargetPath = $PythonExe
        $ProxyShortcut.Arguments = '"' + $ProxyScript + '"'
        $ProxyShortcut.WorkingDirectory = $Root
        $ProxyShortcut.Description = "Start the secure local print bridge at Windows sign-in"
        $ProxyShortcut.Save()
        Write-Host "Secure bridge startup shortcut created: $ProxyShortcutPath" -ForegroundColor Green
    }
}

Write-Host "Startup shortcut created: $ShortcutPath" -ForegroundColor Green
Write-Host "The application starts when this Windows user signs in."
Write-Host "To remove it, delete the shortcut above from the Startup folder."
if ($Role -eq "server") {
    Write-Warning "For printer sharing, run the server once with appropriate permission to create the Windows Firewall rules."
}

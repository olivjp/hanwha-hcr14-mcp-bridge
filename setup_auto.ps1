<#
.SYNOPSIS
    Automatic setup and launcher for Hanwha HCR-14 MCP & Modbus TCP Bridge (Windows).
.DESCRIPTION
    1. Auto-detects Python 3.10+ and creates bridge_settings.json with a random local token.
    2. Runs the 7 offline E2E tests to verify the installation.
    3. Optionally registers 'hanwha-hcr14' in ~/.gemini/config/mcp_config.json (-RegisterMcp).
    4. Optionally opens inbound TCP port 502 in Windows Firewall (-ConfigureFirewall, run as Admin).
    5. Detects local IP on the robot subnet and tests connectivity to the HCR-14 (:502).
    6. Optionally starts bridge_server.py (-StartBridge).
#>
param(
    [string]$RobotIp = "192.168.1.104",
    [string]$SubnetPrefix = "192.168.1.",
    [switch]$RegisterMcp,
    [switch]$ConfigureFirewall,
    [switch]$SkipTests,
    [switch]$StartBridge
)

$ErrorActionPreference = "Stop"
$RepoDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$SettingsPath = Join-Path $RepoDir "bridge_settings.json"
$ExamplePath = Join-Path $RepoDir "bridge_settings.example.json"
$McpServerPath = Join-Path $RepoDir "mcp_server.py"

$PythonCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $PythonCmd) { $PythonCmd = Get-Command python3 -ErrorAction SilentlyContinue }
if (-not $PythonCmd) { throw "Python 3.10+ not found on PATH. Install Python and retry." }
$PythonExe = $PythonCmd.Source

Write-Host "=== Hanwha HCR-14 MCP Bridge — Auto Setup ===" -ForegroundColor Cyan
Write-Host "Python: $PythonExe"
Write-Host "Repo:   $RepoDir`n"

# 1. Create bridge_settings.json with random local token if missing
if (-not (Test-Path $SettingsPath)) {
    Copy-Item -Path $ExamplePath -Destination $SettingsPath -Force
}
$settings = Get-Content -Path $SettingsPath -Raw -Encoding UTF8 | ConvertFrom-Json
$settings.modbus_host = $RobotIp
$settings.audit_log_path = (Join-Path $RepoDir "logs\bridge_audit.jsonl").Replace("\", "/")

$needsToken = (-not $settings.auth_token) -or ($settings.auth_token -like "REPLACE-*") -or ($settings.auth_token -like "DEFINA-*")
if ($needsToken) {
    $bytes = New-Object byte[] 16
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $hex = ($bytes | ForEach-Object { $_.ToString("x2") }) -join ""
    $settings.auth_token = "hcr14-local-$hex"
    Write-Host "[OK] Generated local auth_token in bridge_settings.json (kept hidden)." -ForegroundColor Green
}
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($SettingsPath, ($settings | ConvertTo-Json -Depth 6), $utf8NoBom)
$token = [string]$settings.auth_token

# 2. Run offline E2E tests
if (-not $SkipTests) {
    Write-Host "`nRunning offline E2E test suite (7 tests)..." -ForegroundColor Cyan
    & $PythonExe (Join-Path $RepoDir "tests\test_bridge_and_mcp.py")
    if ($LASTEXITCODE -ne 0) { throw "Offline tests failed!" }
}

# 3. Register MCP server in ~/.gemini/config/mcp_config.json (optional)
if ($RegisterMcp) {
    $mcpConfigPath = Join-Path $env:USERPROFILE ".gemini\config\mcp_config.json"
    $mcpDir = Split-Path -Parent $mcpConfigPath
    if (-not (Test-Path $mcpDir)) { New-Item -ItemType Directory -Path $mcpDir -Force | Out-Null }

    if (Test-Path $mcpConfigPath) {
        $bak = "$mcpConfigPath.bak.$(Get-Date -Format 'yyyyMMdd_HHmmss')"
        Copy-Item -Path $mcpConfigPath -Destination $bak -Force
        $mcpObj = Get-Content -Path $mcpConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
    } else {
        $mcpObj = [PSCustomObject]@{}
    }
    if (-not ($mcpObj.PSObject.Properties.Name -contains "mcpServers")) {
        $mcpObj | Add-Member -NotePropertyName "mcpServers" -NotePropertyValue ([PSCustomObject]@{})
    }
    $entry = [PSCustomObject]@{
        command = $PythonExe
        args    = @($McpServerPath)
        env     = [PSCustomObject]@{
            HCR14_BRIDGE_URL   = "http://127.0.0.1:8080"
            HCR14_AUTH_TOKEN   = $token
            HCR14_HTTP_TIMEOUT = "60.0"
            PYTHONUTF8         = "1"
        }
    }
    if ($mcpObj.mcpServers.PSObject.Properties.Name -contains "hanwha-hcr14") {
        $mcpObj.mcpServers."hanwha-hcr14" = $entry
    } else {
        $mcpObj.mcpServers | Add-Member -NotePropertyName "hanwha-hcr14" -NotePropertyValue $entry
    }
    [System.IO.File]::WriteAllText($mcpConfigPath, ($mcpObj | ConvertTo-Json -Depth 10), $utf8NoBom)
    Write-Host "[OK] Registered 'hanwha-hcr14' MCP server in $mcpConfigPath." -ForegroundColor Green
    Write-Host "     Reload MCP servers in your AI client to activate hcr14_* tools." -ForegroundColor Yellow
}

# 4. Configure Windows Firewall for inbound TCP 502 (optional, requires Admin)
if ($ConfigureFirewall) {
    $ruleName = "HCR14-Modbus-TCP-502"
    $existing = Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue
    if ($existing) {
        Write-Host "[OK] Firewall rule '$ruleName' already exists." -ForegroundColor Green
    } else {
        try {
            New-NetFirewallRule -DisplayName $ruleName -Direction Inbound -Protocol TCP -LocalPort 502 `
                -RemoteAddress "$($SubnetPrefix)0/24" -Action Allow -Profile Any | Out-Null
            Write-Host "[OK] Firewall rule '$ruleName' created for port 502/TCP." -ForegroundColor Green
        } catch {
            Write-Host "[ERROR] Run PowerShell as Administrator to create the firewall rule: $_" -ForegroundColor Red
        }
    }
}

# 5. Detect PC IP on the robot subnet
Write-Host "`nChecking network interfaces..." -ForegroundColor Cyan
$labIps = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.IPAddress -like "$SubnetPrefix*" }

if ($labIps) {
    foreach ($ip in $labIps) {
        Write-Host "[OK] Local IP on robot subnet: $($ip.IPAddress) ($($ip.InterfaceAlias))" -ForegroundColor Green
        Write-Host "     -> Enter THIS IP in Teach Pendant: Device Setting -> MODBUS TCP -> Edit Device (Slave ID = 1)" -ForegroundColor Yellow
    }
} else {
    Write-Host "[INFO] No $SubnetPrefix* IP detected right now. Connect to the robot network before operating." -ForegroundColor Yellow
}

# 6. Test robot connectivity on port 502
$tcpTest = Test-NetConnection -ComputerName $RobotIp -Port 502 -WarningAction SilentlyContinue
if ($tcpTest.TcpTestSucceeded) {
    Write-Host "[OK] Robot reachable at $RobotIp`:502! Running read-only telemetry check..." -ForegroundColor Green
    & $PythonExe (Join-Path $RepoDir "scan_telemetry.py") --host $RobotIp
} else {
    Write-Host "[INFO] $RobotIp`:502 not reachable right now (expected if offline or Rodi is still booting)." -ForegroundColor DarkGray
}

# 7. Start bridge server if requested
if ($StartBridge) {
    Write-Host "`nStarting bridge_server.py..." -ForegroundColor Cyan
    & $PythonExe (Join-Path $RepoDir "bridge_server.py") --config $SettingsPath
}

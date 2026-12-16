# Builds the office-live daemon from source and registers the task that starts it.
# Runs under Windows PowerShell 5.1 as the logged-on user, without elevation. ASCII only:
# 5.1 reads a script without a BOM in the ANSI code page.
param(
    [string]$Source,
    [string]$Version,
    [string]$Raw,
    [switch]$Uninstall
)

$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:LOCALAPPDATA 'office-live'
$task = 'office-live'
$exe = Join-Path $dir 'office-live-daemon.exe'

function Stop-Daemon {
    $running = Get-Process -Name 'office-live-daemon' -ErrorAction SilentlyContinue
    if ($running) {
        $running | Stop-Process -Force
        $running | Wait-Process -Timeout 10
    }
    # A killed daemon leaves its endpoint file behind.
    $endpoint = Join-Path $dir 'endpoint'
    if (Test-Path $endpoint) { Remove-Item $endpoint -Force }
}

if ($Uninstall) {
    Stop-Daemon
    if (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $task -Confirm:$false
    }
    if (Test-Path $dir) { Remove-Item $dir -Recurse -Force }
    'removed'
    exit 0
}

$allowed = @($Raw -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ })
$invalid = @($allowed | Where-Object { $_ -notmatch '^[A-Za-z][A-Za-z0-9_.]*$' })
if ($invalid) { throw "not a ProgID: $($invalid -join ', ')" }

$csc = @('Framework64', 'Framework') |
    ForEach-Object { Join-Path $env:WINDIR "Microsoft.NET\$_\v4.0.30319\csc.exe" } |
    Where-Object { Test-Path $_ } |
    Select-Object -First 1
if (-not $csc) { throw 'csc.exe from .NET Framework 4 was not found under %WINDIR%\Microsoft.NET.' }

Stop-Daemon
$src = Join-Path $dir 'src'
if (Test-Path $src) { Remove-Item $src -Recurse -Force }
New-Item -ItemType Directory -Force $src | Out-Null
Copy-Item (Join-Path $Source '*.cs') $src
$build = 'namespace OfficeLive { static class BuildInfo { public const string Version = "' + $Version + '"; } }'
Set-Content -Path (Join-Path $src 'BuildInfo.cs') -Value $build -Encoding ASCII

# Raw COM access, calls included, is on for the ProgIDs this setup names and for no others: a setup without
# -Raw turns it off, so that an update never carries the list over unseen.
$rawFile = Join-Path $dir 'raw'
if ($allowed) { Set-Content -Path $rawFile -Value $allowed -Encoding ASCII }
elseif (Test-Path $rawFile) { Remove-Item $rawFile -Force }

$sources = Get-ChildItem (Join-Path $src '*.cs') | ForEach-Object FullName
$output = & $csc /nologo /target:winexe /optimize+ /warn:0 "/out:$exe" /r:System.Web.Extensions.dll /r:System.Drawing.dll $sources 2>&1
if ($LASTEXITCODE -ne 0) { throw "csc failed:`n$($output -join "`n")" }

# Interactive + Limited pins the daemon to the user's desktop session at medium integrity,
# the only place a running Office instance is reachable from.
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$action = New-ScheduledTaskAction -Execute $exe
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $task -Action $action -Principal $principal -Settings $settings -Force | Out-Null

@{ dir = $dir; version = $Version; raw = $allowed } | ConvertTo-Json -Compress

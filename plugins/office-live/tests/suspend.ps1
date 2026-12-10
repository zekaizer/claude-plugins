# Freezes or thaws every process with the given name, to make an Office app stop answering
# COM calls the way a hung one does. Used by tests/test_integration.py.
param(
    [Parameter(Mandatory)][string]$Name,
    [switch]$Resume
)

$ErrorActionPreference = 'Stop'
$signature = @'
[DllImport("ntdll.dll")] public static extern int NtSuspendProcess(IntPtr process);
[DllImport("ntdll.dll")] public static extern int NtResumeProcess(IntPtr process);
'@
$nt = Add-Type -MemberDefinition $signature -Name Nt -Namespace OfficeLiveTest -PassThru
foreach ($process in Get-Process -Name $Name) {
    if ($Resume) { [void]$nt::NtResumeProcess($process.Handle) } else { [void]$nt::NtSuspendProcess($process.Handle) }
}

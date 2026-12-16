# Registers a Scripting.Dictionary in the running object table and serves calls to it until the
# process is killed. It gives the raw commands an automation server to read that is not Office.
# tests/test_integration.py starts it in the desktop session.
# ASCII only: Windows PowerShell 5.1 reads a script without a BOM in the ANSI code page.
$ErrorActionPreference = 'Stop'
$signature = @'
[DllImport("oleaut32.dll", PreserveSig = false)]
public static extern void RegisterActiveObject([MarshalAs(UnmanagedType.IUnknown)] object unknown, ref Guid clsid, uint flags, out uint handle);
'@
$ole = Add-Type -MemberDefinition $signature -Name Ole -Namespace OfficeLiveTest -PassThru
$hangul = -join ([char]0xD55C, [char]0xAE00) # "hangul" in Hangul

$inner = New-Object -ComObject Scripting.Dictionary
$inner.Add('a', 1)
$inner.Add('b', 2)
$root = New-Object -ComObject Scripting.Dictionary
$root.Add('name', 'fixture')
$root.Add($hangul, $hangul)
$root.Add('inner', $inner)
$root.Add('mixed', [object[]](1, 'two', $true))
$root.Add('long', 'x' * 5000)
$root.Add('when', [datetime]'2026-12-16T09:30:00')

$clsid = [type]::GetTypeFromProgID('Scripting.Dictionary').GUID
$handle = [uint32]0
$ole::RegisterActiveObject($root, [ref]$clsid, 0, [ref]$handle)

# Calls from the daemon arrive as window messages on this STA thread.
Add-Type -AssemblyName System.Windows.Forms
[Windows.Forms.Application]::Run()

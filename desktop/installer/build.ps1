param(
    [Parameter(Mandatory=$true)][string]$PayloadZip,
    [string]$OutputDirectory = (Join-Path $PSScriptRoot 'dist'),
    [string]$OutputName = '규모검토-설치.exe'
)
$ErrorActionPreference = 'Stop'
$payload = (Resolve-Path -LiteralPath $PayloadZip).Path
if ([IO.Path]::GetExtension($payload) -ne '.zip') { throw 'Payload must be a ZIP archive.' }
$digest = (Get-FileHash -LiteralPath $payload -Algorithm SHA256).Hash.ToLowerInvariant()
$temporary = Join-Path $PSScriptRoot ('build-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $temporary, $OutputDirectory -Force | Out-Null
$info = Join-Path $temporary 'PayloadInfo.cs'
[IO.File]::WriteAllText($info, ('internal static class PayloadInfo { internal const string Sha256 = "' + $digest + '"; }'), [Text.UTF8Encoding]::new($false))
$output = Join-Path $OutputDirectory $OutputName
if (Test-Path -LiteralPath $output) {
    $workspace = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
    $resolvedOutput = [IO.Path]::GetFullPath($output)
    if (-not $resolvedOutput.StartsWith($workspace + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) { throw 'Build output must be inside the workspace for dated backups.' }
    & (Join-Path $workspace '.venv/Scripts/python.exe') -B -X utf8 -m research.file_history $resolvedOutput | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not preserve previous installer.' }
}
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$arguments = @('/nologo','/target:winexe','/platform:x64','/optimize+',('/out:' + $output),('/win32manifest:' + (Join-Path $PSScriptRoot '..\host\app.manifest')),('/resource:' + $payload + ',payload.zip'))
foreach ($reference in @('System.dll','System.Core.dll','System.Windows.Forms.dll','System.Drawing.dll','System.Web.Extensions.dll','System.IO.Compression.dll','System.IO.Compression.FileSystem.dll')) { $arguments += '/reference:' + $reference }
$arguments += (Join-Path $PSScriptRoot 'Installer.cs'), $info
& $compiler @arguments
if ($LASTEXITCODE -ne 0) { throw 'Installer compilation failed.' }
$record = @{ installer = [IO.Path]::GetFullPath($output); installer_sha256 = (Get-FileHash -LiteralPath $output -Algorithm SHA256).Hash; payload = $payload; payload_sha256 = $digest; payload_bytes = (Get-Item -LiteralPath $payload).Length }
$record | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $OutputDirectory 'installer-build.json') -Encoding utf8
$record | Format-List

param([string]$OutputDirectory = (Join-Path $PSScriptRoot 'dist'), [switch]$NativeVerification, [switch]$WorkspaceExecution)
$ErrorActionPreference = 'Stop'
$version = '1.0.2792.45'
$expectedHash = '02FFD77440C09B5FF60F5F06DEFDC3FB07FB5630077C7CF6115BF6BE793F91E3'
$vendor = Join-Path $PSScriptRoot 'vendor'
$package = Join-Path $vendor "microsoft.web.webview2.$version.nupkg"
New-Item -ItemType Directory -Path $vendor -Force | Out-Null
if (-not (Test-Path -LiteralPath $package)) {
    Invoke-WebRequest -Uri "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/$version/microsoft.web.webview2.$version.nupkg" -OutFile $package
}
if ((Get-FileHash -LiteralPath $package -Algorithm SHA256).Hash -ne $expectedHash) { throw 'WebView2 package SHA256 mismatch.' }
$sdk = Join-Path $vendor 'webview2'
if (-not (Test-Path -LiteralPath $sdk)) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::ExtractToDirectory($package, $sdk)
}
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $compiler)) { throw '.NET Framework 4.8 compiler is required.' }
New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
$output = Join-Path $OutputDirectory 'SitePlanner.exe'
if (Test-Path -LiteralPath $output) {
    $backup = Join-Path $PSScriptRoot ('backups\' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
    New-Item -ItemType Directory -Path $backup -Force | Out-Null
    Get-ChildItem -LiteralPath $OutputDirectory -File | Copy-Item -Destination $backup
}
$references = @('System.dll','System.Core.dll','System.Windows.Forms.dll','System.Drawing.dll','System.Web.Extensions.dll', (Join-Path $sdk 'lib\net462\Microsoft.Web.WebView2.Core.dll'), (Join-Path $sdk 'lib\net462\Microsoft.Web.WebView2.WinForms.dll'))
$arguments = @('/nologo','/target:winexe','/platform:x64','/optimize+',('/out:' + $output),('/win32manifest:' + (Join-Path $PSScriptRoot 'app.manifest')))
if ($NativeVerification) { $arguments += '/define:NATIVE_VERIFICATION' }
if ($WorkspaceExecution) { $arguments += '/define:SITE_WORKSPACE' }
$arguments += $references | ForEach-Object { '/reference:' + $_ }
$arguments += Join-Path $PSScriptRoot 'SitePlanner.cs'
& $compiler @arguments
if ($LASTEXITCODE -ne 0) { throw 'Native host compilation failed.' }
Copy-Item -LiteralPath (Join-Path $sdk 'lib\net462\Microsoft.Web.WebView2.Core.dll'), (Join-Path $sdk 'lib\net462\Microsoft.Web.WebView2.WinForms.dll'), (Join-Path $sdk 'runtimes\win-x64\native\WebView2Loader.dll'), (Join-Path $PSScriptRoot 'SitePlanner.exe.config') -Destination $OutputDirectory -Force
$licenses = Join-Path $OutputDirectory 'licenses'
New-Item -ItemType Directory -Path $licenses -Force | Out-Null
Copy-Item -LiteralPath (Join-Path $sdk 'LICENSE.txt') -Destination (Join-Path $licenses 'WebView2-LICENSE.txt') -Force
Get-FileHash -LiteralPath $output -Algorithm SHA256 | Format-List
Write-Output "Built: $output"

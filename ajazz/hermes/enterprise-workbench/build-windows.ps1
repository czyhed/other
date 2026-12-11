# Run in a Windows x64 developer environment with the repository's pinned Node/pnpm.
[CmdletBinding()] param([Parameter(Mandatory)][uri]$ApiOrigin,[Parameter(Mandatory)][string]$Publisher,[switch]$UsePreparedX64Payload)
$ErrorActionPreference='Stop'
if ($env:OS -ne 'Windows_NT') { throw 'Use a Windows builder.' }
if (!$UsePreparedX64Payload -and [Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne 'X64') { throw 'A native x64 builder is required to build a fresh agent payload.' }
if ((& node -p 'process.arch') -ne 'x64') { throw 'Select the pinned x64 Node toolchain.' }
if ($ApiOrigin.Scheme -ne 'https' -or $ApiOrigin.UserInfo -or $ApiOrigin.PathAndQuery -ne '/' -or $ApiOrigin.Fragment) {throw 'ApiOrigin must be an HTTPS origin.'}
if ($Publisher -notmatch '^CN=') {throw 'Specify your MSIX certificate subject, e.g. CN=Example Company.'}
$root=Split-Path $PSScriptRoot -Parent
Push-Location (Join-Path $root 'apps/desktop')
$names=@('WORKBENCH_WINDOWS_BUILD','WORKBENCH_MSIX_PUBLISHER','VITE_WORKBENCH_EDITION','HERMES_DESKTOP_VARIANT');$old=@{}
foreach($n in $names){$old[$n]=[Environment]::GetEnvironmentVariable($n,'Process')}
try {
  $env:WORKBENCH_WINDOWS_BUILD='1'; $env:WORKBENCH_MSIX_PUBLISHER=$Publisher
  $env:VITE_WORKBENCH_EDITION='employee'; $env:HERMES_DESKTOP_VARIANT='bundled'
  New-Item -ItemType Directory -Force 'build' | Out-Null
  [IO.File]::WriteAllText((Join-Path (Get-Location) 'build/employee-config.json'),(@{api_origin=$ApiOrigin.GetLeftPart('Authority')} | ConvertTo-Json -Compress))
  if ($UsePreparedX64Payload) {
    $payload = (Resolve-Path 'build/agent-payload').Path
    $manifest = Get-Content -Raw (Join-Path $payload 'manifest.json') | ConvertFrom-Json
    if ($manifest.target -ne 'win32-x64' -or !$manifest.runtime.storePython -or !$manifest.runtime.commands.hermes) {throw 'Expected a complete Windows x64 agent payload'}
    $python = Join-Path $payload $manifest.runtime.storePython
    & $python -I (Join-Path $root 'scripts/bundles/payload.py') verify-employee-tools $payload
    if ($LASTEXITCODE) {throw 'Recreate the prepared employee payload with prepare-windows-payload.py.'}
    $pythonPlatform = & $python -I -c 'import sysconfig; print(sysconfig.get_platform())'
    if ($LASTEXITCODE -or $pythonPlatform -ne 'win-amd64') {throw 'Bundled Python failed its x64 execution check'}
    foreach ($module in 'hermes_cli/runtime_provider.py','hermes_cli/inventory.py') {
      $bundled = Join-Path (Join-Path $payload $manifest.runtime.repoDir) $module
      if ((Get-FileHash $bundled).Hash -ne (Get-FileHash (Join-Path $root $module)).Hash) {throw "Stale employee module: $module"}
    }
  } else {
    & pnpm run payload; if($LASTEXITCODE -ne 0){throw 'Agent payload failed'}
  }
  & pnpm run build; if($LASTEXITCODE -ne 0){throw 'Employee desktop build failed'}
  & pnpm run builder --win msix --x64 --publish never; if($LASTEXITCODE -ne 0){throw 'MSIX packaging failed'}
  $out=Get-ChildItem 'release-employee/AJAZZ-Workbench-*-x64.msix' | Sort-Object LastWriteTime -Descending | Select-Object -First 1
  if(!$out){throw 'No employee MSIX found'}
  & (Join-Path $PSScriptRoot 'checks/windows-employee.ps1') -Package $out.FullName
} finally {
  foreach($n in $names){[Environment]::SetEnvironmentVariable($n,$old[$n],'Process')};Pop-Location
}

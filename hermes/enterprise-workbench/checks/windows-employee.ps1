# Inspect only. This script neither installs a package nor trusts a certificate.
[CmdletBinding()]param([Parameter(Mandatory)][string]$Package)
$ErrorActionPreference='Stop';Add-Type -AssemblyName System.IO.Compression.FileSystem
$file=(Resolve-Path $Package).Path
$archive=[IO.Compression.ZipFile]::OpenRead($file)
try {
  function Read-PackageText($entry) {$r=[IO.StreamReader]::new($entry.Open());try{return $r.ReadToEnd()}finally{$r.Dispose()}}
  [xml]$manifest=Read-PackageText ($archive.GetEntry('AppxManifest.xml'))
  if($manifest.Package.Identity.Name -ne 'AJAZZ.EmployeeWorkbench'){throw 'Not an employee MSIX'}
  if ($manifest.Package.Identity.ProcessorArchitecture -ne 'x64') {throw 'Employee MSIX must target x64'}
  $expectedName = 'AJAZZ AI ' + [char]0x5DE5 + [char]0x4F5C + [char]0x53F0
  if ($manifest.Package.Properties.DisplayName -ne $expectedName -or $manifest.Package.Applications.Application.VisualElements.DisplayName -ne $expectedName) {throw 'Wrong employee display name'}
  $version=[version]$manifest.Package.Identity.Version
  if($version.Major -lt 1000 -or $version.Revision -ne 0){throw "Invalid employee MSIX version: $version"}
  if($manifest.SelectNodes("//*[local-name()='Protocol' and @Name='hermes']").Count){throw 'Employee package registers the personal Hermes protocol'}
  $names=$archive.Entries | ForEach-Object {[uri]::UnescapeDataString($_.FullName).Replace('\','/')}
  foreach($suffix in '/resources/app.asar','/resources/enterprise/config.json','/resources/enterprise/validation_profile.py','/resources/enterprise/owned_gateway.py','/resources/install-stamp.json','/resources/agent-payload/manifest.json'){
    if(!($names | Where-Object {$_.EndsWith($suffix)})){throw "Missing $suffix"}
  }
  $entry=$archive.Entries | Where-Object {$_.FullName.Replace('\','/').EndsWith('/resources/enterprise/config.json')} | Select-Object -First 1
  $cfg=(Read-PackageText $entry)|ConvertFrom-Json
  if(@($cfg.PSObject.Properties).Count -ne 1 -or ([uri]$cfg.api_origin).Scheme -ne 'https'){throw 'Invalid embedded corporate configuration'}
  $stamp=$archive.Entries | Where-Object {$_.FullName.Replace('\','/').EndsWith('/resources/install-stamp.json')} | Select-Object -First 1
  $runtime=((Read-PackageText $stamp)|ConvertFrom-Json).runtime
  foreach($rel in $runtime.storePython,$runtime.commands.hermes){if(!$rel -or !($names | Where-Object {$_.EndsWith('/resources/agent-payload/'+$rel.Replace('\','/'))})){throw 'Missing declared runtime'}}
  Write-Output "Package identity: $($manifest.Package.Identity.Name); architecture: $($manifest.Package.Identity.ProcessorArchitecture); runtime layout: OK"
}finally{$archive.Dispose()}
Get-FileHash -Algorithm SHA256 $file
Get-AuthenticodeSignature $file | Select-Object Status,StatusMessage

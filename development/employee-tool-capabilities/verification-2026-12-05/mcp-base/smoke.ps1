$ErrorActionPreference = 'Stop'
$source = '\\Mac\Home\Downloads\AJAZZ-AI-Workbench-Windows-EXE\AJAZZ-Workbench-x64-Lite-RC6-Trim1-Portable.zip'
$component = Join-Path $PSScriptRoot 'mcp-base.zip'
$expectedBase='b500838814a4d7fa5cf1d0aa591b8f0d5fd235fbc4766cfe6b8a3f1b3642fd6c'
$expectedComponent='6361154fe6ed7a38d85d5e78cab40b6e7f610feee3ea6287c8fd2307e9efdefc'
if ((Get-FileHash $source).Hash -ne $expectedBase -or (Get-FileHash $component).Hash -ne $expectedComponent) { throw 'Input checksum mismatch' }
$root = Join-Path $env:TEMP ('mcp-qa-' + [guid]::NewGuid().ToString('N'))
[void](New-Item -ItemType Directory -Path $root)
try {
  $runtime = 'resources/agent-payload/tools/python-3.14.9+20261021-win32-x64'
  & tar.exe -xf $source -C $root ($runtime+'/') 'resources/agent-payload/venv/'
  if ($LASTEXITCODE) { throw 'Unable to extract the test runtime' }
  $python = Join-Path $root ($runtime+'/python.exe')
  & $python -I -B -c "import importlib.util,sys; sys.exit(0 if importlib.util.find_spec('mcp') is None else 1)"
  if ($LASTEXITCODE) { throw 'Expected clean lightweight runtime' }
  & tar.exe -xf $component -C $root
  if ($LASTEXITCODE) { throw 'Component extraction failed' }
  $fixture = Join-Path $root 'fixture.py'
  Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'stdio_probe.py') -Destination $fixture
  Write-Output ('Guest OS architecture: '+[System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture)
  & $python -I -B $fixture
  if ($LASTEXITCODE) { throw 'MCP test failed' }
} finally {
  if ((Split-Path $root -Parent) -eq $env:TEMP -and (Split-Path $root -Leaf) -match '^mcp-qa-[a-f0-9]{32}$') { Remove-Item -LiteralPath $root -Recurse -Force }
}

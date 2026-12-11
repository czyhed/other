const {execFile} = require('node:child_process');
const path = require('node:path');

// The employee identity selects Electron's userData before app.ready. Use the
// current Windows user's network stack even during that pre-ready phase. Only
// this fixed program is visible in argv; credentials travel over a private pipe.
const transport = String.raw`
$ErrorActionPreference = 'Stop'
try {
  $reader = [IO.StreamReader]::new([Console]::OpenStandardInput(), [Text.Encoding]::UTF8)
  $inputData = ConvertFrom-Json -InputObject ($reader.ReadToEnd())
  $uri = [Uri]$inputData.url
  [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::SystemDefault
  $request = [Net.HttpWebRequest]::CreateHttp($uri)
  $request.AllowAutoRedirect = $false
  $request.Method = $inputData.method
  if ($uri.IsLoopback) { $request.Proxy = $null }
  else { $request.Proxy = [Net.WebRequest]::GetSystemWebProxy() }
  if ($inputData.authorization) { $request.Headers['Authorization'] = $inputData.authorization }
  if ($null -ne $inputData.body) {
    $bytes = [Text.Encoding]::UTF8.GetBytes($inputData.body)
    $request.ContentType = 'application/json'
    $request.ContentLength = $bytes.Length
    $stream = $request.GetRequestStream()
    try { $stream.Write($bytes, 0, $bytes.Length) } finally { $stream.Dispose() }
  } elseif ($request.Method -eq 'POST') { $request.ContentLength = 0 }
  try { $response = $request.GetResponse() }
  catch [Net.WebException] {
    $response = $_.Exception.Response
    if ($null -eq $response) { exit 1 }
  }
  try {
    $status = [int]$response.StatusCode
    $out = [Console]::OpenStandardOutput()
    $prefix = [Text.Encoding]::ASCII.GetBytes([string]$status + [char]10)
    $out.Write($prefix, 0, $prefix.Length)
    if ($status -ge 200 -and $status -lt 300 -and $status -notin 204,205) {
      $response.GetResponseStream().CopyTo($out)
    }
  } finally { $response.Dispose() }
} catch { exit 1 }
`;

function windowsFetch(url, {method, headers, body, signal}, maxBytes) {
  const powershell = path.join(process.env.SystemRoot, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe');
  return new Promise((resolve, reject) => {
    const failed = () => reject(new Error('Windows enterprise request failed'));
    const child = execFile(powershell, ['-NoLogo', '-NoProfile', '-NonInteractive', '-Command', transport],
      {windowsHide:true, encoding:'buffer', signal, maxBuffer:maxBytes + 4}, (error, stdout) => {
        if (error || stdout[3] !== 10) return failed();
        const status = Number(stdout.toString('ascii', 0, 3));
        if (!Number.isInteger(status) || status < 200 || status > 599) return failed();
        resolve(new Response(stdout.length > 4 ? stdout.subarray(4) : null, {status}));
      });
    child.stdin.once('error', failed);
    child.stdin.end(JSON.stringify({url:url.href, method, authorization:headers.Authorization, body}));
  });
}

module.exports = {windowsFetch};

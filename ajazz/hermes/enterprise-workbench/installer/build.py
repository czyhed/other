"""On Windows, wrap a frozen portable release using the in-box .NET compiler."""
import argparse
import hashlib
import os
import subprocess
import tempfile
import zipfile
from pathlib import Path

RELEASES = {
    '23fdebf7a522bd771c889e54cd1e7435803fe77fbe377d472e1fa09e5b51d484': 'RC5',
    'd86454fbba3f2bb28060963bc29360a4e21fe2b9346181d6c6baa909d9895f07': 'RC6',
}


def build(portable, output):
    with portable.open('rb') as source:
        digest = hashlib.file_digest(source, 'sha256').hexdigest()
    if digest not in RELEASES:
        raise ValueError('Expected a frozen portable ZIP with a known SHA-256')
    tag = RELEASES[digest]
    output.mkdir(parents=True, exist_ok=True)
    final = output / f'AJAZZ-Workbench-x64-Lite-{tag}-Install.zip'
    if final.exists():
        raise FileExistsError(final)
    compiler = Path(os.environ['SystemRoot']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    sources = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(dir=output) as folder:
        exe = Path(folder) / f'AJAZZ-Setup-{tag}.exe'
        release_source = Path(folder) / 'Release.cs'
        release_source.write_text(
            'internal static partial class LiteSetup {\n'
            f'    const string ReleaseTag = "{tag}";\n'
            f'    const string ArchiveHash = "{digest}";\n'
            '}\n', encoding='ascii',
        )
        arguments = [
            str(compiler), '/nologo', '/optimize+', '/platform:x64', '/target:exe',
            '/codepage:65001', f'/out:{exe}', f'/win32manifest:{sources / "setup.manifest"}',
            f'/resource:{portable.resolve()},release.zip', '/r:System.IO.Compression.dll',
            '/r:System.Windows.Forms.dll', '/r:Microsoft.CSharp.dll', str(sources / 'LiteSetup.cs'), str(release_source),
        ]
        subprocess.run(arguments, check=True, timeout=600)
        candidate = Path(folder) / 'candidate.zip'
        with zipfile.ZipFile(candidate, 'x', compression=zipfile.ZIP_STORED) as archive:
            archive.write(exe, exe.name)
        if candidate.stat().st_size >= 500_000_000:
            raise ValueError('Installer ZIP exceeds the download limit')
        candidate.rename(final)  # Windows fails if another build already produced this target.
    return final


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('portable', type=Path)
    parser.add_argument('output', type=Path)
    options = parser.parse_args()
    print(build(options.portable, options.output))

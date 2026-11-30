param([string]$Python = 'python')

$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    foreach ($runtime in @('vendor\ffmpeg.exe', 'vendor\node.exe')) {
        if (!(Test-Path -LiteralPath $runtime -PathType Leaf)) {
            throw "Missing $runtime. See the Windows build instructions in README.md."
        }
    }
    $options = @(
        '--onefile', '--windowed', '--noconfirm', '--noupx',
        '--name', 'DJWorkbench', '--manifest', 'windows-dpi.manifest',
        '--exclude-module', 'numpy',
        '--add-binary', 'vendor\ffmpeg.exe:vendor',
        '--add-data', 'vendor\node.exe:vendor',
        '--copy-metadata', 'yt-dlp',
        '--copy-metadata', 'yt-dlp-ejs',
        '--collect-data', 'yt_dlp_ejs',
        '--collect-data', 'libtakiyasha',
        '--copy-metadata', 'libtakiyasha',
        '--add-data', 'LICENSE:.',
        '--add-data', 'THIRD_PARTY_NOTICES.txt:.',
        '--add-data', 'licenses:licenses',
        'converter.py'
    )
    & $Python -m PyInstaller @options
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed with exit code $LASTEXITCODE."
    }
}
finally {
    Pop-Location
}

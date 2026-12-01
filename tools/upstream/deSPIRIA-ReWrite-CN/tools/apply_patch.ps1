param(
    [string]$SourceCdi,
    [string]$OutputCdi
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$repoRoot = Split-Path -Parent $PSScriptRoot
$patchPath = Join-Path $repoRoot 'patches\deSPIRIA_REWRITE_CN_build43.dspatch'
if ([string]::IsNullOrWhiteSpace($SourceCdi)) {
    $SourceCdi = Join-Path $repoRoot 'jszj.cdi'
}
if ([string]::IsNullOrWhiteSpace($OutputCdi)) {
    $OutputCdi = Join-Path $repoRoot 'deSPIRIA_REWRITE_CN_build43.cdi'
}

$SourceCdi = [System.IO.Path]::GetFullPath($SourceCdi)
$OutputCdi = [System.IO.Path]::GetFullPath($OutputCdi)
if (-not (Test-Path -LiteralPath $SourceCdi -PathType Leaf)) {
    throw "找不到原版镜像：$SourceCdi"
}
if (-not (Test-Path -LiteralPath $patchPath -PathType Leaf)) {
    throw "找不到补丁文件：$patchPath"
}
if ($SourceCdi -eq $OutputCdi) {
    throw '输出路径不能与原版镜像相同。'
}

$patchStream = [System.IO.File]::OpenRead($patchPath)
$gzipStream = [System.IO.Compression.GZipStream]::new(
    $patchStream,
    [System.IO.Compression.CompressionMode]::Decompress
)
$reader = [System.IO.BinaryReader]::new($gzipStream)

try {
    $magic = [System.Text.Encoding]::ASCII.GetString($reader.ReadBytes(8))
    if ($magic -ne "DSP43P1`0") {
        throw '补丁格式不正确。'
    }
    $expectedSourceHash = [System.Text.Encoding]::ASCII.GetString($reader.ReadBytes(64))
    $expectedTargetHash = [System.Text.Encoding]::ASCII.GetString($reader.ReadBytes(64))
    $targetSize = $reader.ReadUInt64()
    $entryCount = $reader.ReadUInt32()

    $actualSourceHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $SourceCdi).Hash
    if ($actualSourceHash -ne $expectedSourceHash) {
        throw "原版镜像校验不符。`n需要：$expectedSourceHash`n实际：$actualSourceHash"
    }

    Copy-Item -LiteralPath $SourceCdi -Destination $OutputCdi -Force
    $outputStream = [System.IO.File]::Open(
        $OutputCdi,
        [System.IO.FileMode]::Open,
        [System.IO.FileAccess]::ReadWrite,
        [System.IO.FileShare]::None
    )
    try {
        $outputStream.SetLength([Int64]$targetSize)
        for ($index = 0; $index -lt $entryCount; $index++) {
            $offset = $reader.ReadUInt64()
            $length = $reader.ReadUInt32()
            $payload = $reader.ReadBytes([Int32]$length)
            if ($payload.Length -ne $length) {
                throw "补丁在第 $index 项提前结束。"
            }
            [void]$outputStream.Seek([Int64]$offset, [System.IO.SeekOrigin]::Begin)
            $outputStream.Write($payload, 0, $payload.Length)
        }
    }
    finally {
        $outputStream.Dispose()
    }
}
finally {
    $reader.Dispose()
    $gzipStream.Dispose()
    $patchStream.Dispose()
}

$actualTargetHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $OutputCdi).Hash
if ($actualTargetHash -ne $expectedTargetHash) {
    throw "生成文件校验失败。`n需要：$expectedTargetHash`n实际：$actualTargetHash"
}

Write-Host ''
Write-Host '补丁应用成功。' -ForegroundColor Green
Write-Host "输出：$OutputCdi"
Write-Host "SHA-256：$actualTargetHash"

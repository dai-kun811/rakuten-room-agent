param()

$ErrorActionPreference = "Stop"
$renderer = Join-Path $PSScriptRoot "build-room-x-v3-premium-illustrated.ps1"
& $renderer `
    -BackgroundPath "assets\x-v3\backgrounds\nursery-print-premium-papa.png" `
    -OutputPath "assets\x-v3\pilots\nursery-print-3way-premium-papa.png" `
    -Persona "Papa"

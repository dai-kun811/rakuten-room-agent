param(
    [string]$ConfigPath = "config\room-x-v3-pilot.json",
    [string]$PostId = "proof-01-nursery-print"
)

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$configFile = Join-Path $projectRoot $ConfigPath
$config = Get-Content -LiteralPath $configFile -Raw -Encoding UTF8 | ConvertFrom-Json
$post = $config.pilot_posts | Where-Object { $_.post_id -eq $PostId } | Select-Object -First 1
if ($null -eq $post) {
    throw "Pilot post was not found: $PostId"
}

Add-Type -AssemblyName System.Drawing

function New-RoundedPath {
    param([float]$X, [float]$Y, [float]$Width, [float]$Height, [float]$Radius)
    $path = New-Object System.Drawing.Drawing2D.GraphicsPath
    $diameter = $Radius * 2
    $path.AddArc($X, $Y, $diameter, $diameter, 180, 90)
    $path.AddArc($X + $Width - $diameter, $Y, $diameter, $diameter, 270, 90)
    $path.AddArc($X + $Width - $diameter, $Y + $Height - $diameter, $diameter, $diameter, 0, 90)
    $path.AddArc($X, $Y + $Height - $diameter, $diameter, $diameter, 90, 90)
    $path.CloseFigure()
    return $path
}

function Draw-CoverImage {
    param(
        [System.Drawing.Graphics]$Graphics,
        [System.Drawing.Image]$Image,
        [int]$Width,
        [int]$Height
    )
    $scale = [Math]::Max($Width / $Image.Width, $Height / $Image.Height)
    $sourceWidth = $Width / $scale
    $sourceHeight = $Height / $scale
    $sourceX = ($Image.Width - $sourceWidth) / 2
    $sourceY = ($Image.Height - $sourceHeight) / 2
    $destination = New-Object System.Drawing.RectangleF 0, 0, $Width, $Height
    $source = New-Object System.Drawing.RectangleF $sourceX, $sourceY, $sourceWidth, $sourceHeight
    $Graphics.DrawImage($Image, $destination, $source, [System.Drawing.GraphicsUnit]::Pixel)
}

function Draw-CenteredText {
    param(
        [System.Drawing.Graphics]$Graphics,
        [string]$Text,
        [System.Drawing.Font]$Font,
        [System.Drawing.Brush]$Brush,
        [System.Drawing.RectangleF]$Bounds
    )
    $format = New-Object System.Drawing.StringFormat
    $format.Alignment = [System.Drawing.StringAlignment]::Center
    $format.LineAlignment = [System.Drawing.StringAlignment]::Center
    $format.Trimming = [System.Drawing.StringTrimming]::None
    $Graphics.DrawString($Text, $Font, $Brush, $Bounds, $format)
    $format.Dispose()
}

$installed = New-Object System.Drawing.Text.InstalledFontCollection
$fontNames = @($installed.Families | ForEach-Object { $_.Name })
$fontName = @("Yu Gothic UI", "Yu Gothic", "Meiryo UI", "Meiryo") | Where-Object { $fontNames -contains $_ } | Select-Object -First 1
if (-not $fontName) {
    throw "A Japanese UI font is required."
}

$width = [int]$config.visual_system.canvas.width
$height = [int]$config.visual_system.canvas.height
$backgroundPath = Join-Path $projectRoot $post.background_path
$outputPath = Join-Path $projectRoot $post.visual_path
$outputDirectory = Split-Path -Parent $outputPath
New-Item -ItemType Directory -Path $outputDirectory -Force | Out-Null

$bitmap = New-Object System.Drawing.Bitmap $width, $height
$graphics = [System.Drawing.Graphics]::FromImage($bitmap)
$graphics.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
$graphics.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
$graphics.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
$graphics.TextRenderingHint = [System.Drawing.Text.TextRenderingHint]::AntiAliasGridFit
$background = [System.Drawing.Image]::FromFile($backgroundPath)

$navy = [System.Drawing.Color]::FromArgb(21, 49, 76)
$orange = [System.Drawing.Color]::FromArgb(232, 126, 70)
$cream = [System.Drawing.Color]::FromArgb(249, 246, 239)
$white = [System.Drawing.Color]::White
$muted = [System.Drawing.Color]::FromArgb(64, 78, 89)
$headerBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(238, $navy))
$orangeBrush = New-Object System.Drawing.SolidBrush($orange)
$whiteBrush = New-Object System.Drawing.SolidBrush($white)
$creamBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(242, $cream))
$mutedBrush = New-Object System.Drawing.SolidBrush($muted)
$shadowBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(70, 0, 0, 0))
$headlineFont = New-Object System.Drawing.Font($fontName, 55, [System.Drawing.FontStyle]::Bold, [System.Drawing.GraphicsUnit]::Pixel)
$subheadFont = New-Object System.Drawing.Font($fontName, 31, [System.Drawing.FontStyle]::Bold, [System.Drawing.GraphicsUnit]::Pixel)
$badgeFont = New-Object System.Drawing.Font($fontName, 21, [System.Drawing.FontStyle]::Bold, [System.Drawing.GraphicsUnit]::Pixel)
$labelFont = New-Object System.Drawing.Font($fontName, 28, [System.Drawing.FontStyle]::Bold, [System.Drawing.GraphicsUnit]::Pixel)
$smallFont = New-Object System.Drawing.Font($fontName, 19, [System.Drawing.FontStyle]::Regular, [System.Drawing.GraphicsUnit]::Pixel)

try {
    Draw-CoverImage -Graphics $graphics -Image $background -Width $width -Height $height

    $graphics.FillRectangle($shadowBrush, 0, 0, $width, 238)
    $graphics.FillRectangle($headerBrush, 0, 0, $width, 224)

    $badgePath = New-RoundedPath -X 64 -Y 34 -Width 292 -Height 46 -Radius 23
    $graphics.FillPath($orangeBrush, $badgePath)
    Draw-CenteredText -Graphics $graphics -Text "園プリント｜3分類" -Font $badgeFont -Brush $whiteBrush -Bounds (New-Object System.Drawing.RectangleF 64, 34, 292, 46)
    $badgePath.Dispose()

    $graphics.DrawString("「書いたのに未提出」を防ぐ", $headlineFont, $whiteBrush, 62, 91)
    $graphics.DrawString("未確認 → 要対応 → 保管。提出が済むまでは真ん中から動かさない。", $subheadFont, $creamBrush, 66, 162)

    $beforePath = New-RoundedPath -X 60 -Y 264 -Width 150 -Height 46 -Radius 23
    $afterPath = New-RoundedPath -X 860 -Y 264 -Width 150 -Height 46 -Radius 23
    $graphics.FillPath($headerBrush, $beforePath)
    $graphics.FillPath($headerBrush, $afterPath)
    Draw-CenteredText -Graphics $graphics -Text "BEFORE" -Font $badgeFont -Brush $whiteBrush -Bounds (New-Object System.Drawing.RectangleF 60, 264, 150, 46)
    Draw-CenteredText -Graphics $graphics -Text "AFTER" -Font $badgeFont -Brush $whiteBrush -Bounds (New-Object System.Drawing.RectangleF 860, 264, 150, 46)
    $beforePath.Dispose()
    $afterPath.Dispose()

    $arrowPath = New-RoundedPath -X 752 -Y 455 -Width 96 -Height 96 -Radius 48
    $graphics.FillPath($orangeBrush, $arrowPath)
    Draw-CenteredText -Graphics $graphics -Text "→" -Font $headlineFont -Brush $whiteBrush -Bounds (New-Object System.Drawing.RectangleF 752, 449, 96, 96)
    $arrowPath.Dispose()

    $labels = @(
        @{Text = "未確認"; X = 850; Color = [System.Drawing.Color]::FromArgb(228, 115, 81)},
        @{Text = "要対応"; X = 1115; Color = [System.Drawing.Color]::FromArgb(151, 146, 72)},
        @{Text = "保管"; X = 1380; Color = [System.Drawing.Color]::FromArgb(61, 91, 128)}
    )
    foreach ($label in $labels) {
        $labelBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(238, $label.Color))
        $labelPath = New-RoundedPath -X $label.X -Y 706 -Width 190 -Height 60 -Radius 30
        $graphics.FillPath($shadowBrush, ($labelPath.Clone()))
        $graphics.FillPath($labelBrush, $labelPath)
        Draw-CenteredText -Graphics $graphics -Text $label.Text -Font $labelFont -Brush $whiteBrush -Bounds (New-Object System.Drawing.RectangleF $label.X, 706, 190, 60)
        $labelPath.Dispose()
        $labelBrush.Dispose()
    }

    $notePath = New-RoundedPath -X 840 -Y 792 -Width 650 -Height 64 -Radius 20
    $graphics.FillPath($creamBrush, $notePath)
    Draw-CenteredText -Graphics $graphics -Text "買い足さず、封筒3枚からでも始められます" -Font $smallFont -Brush $mutedBrush -Bounds (New-Object System.Drawing.RectangleF 852, 796, 626, 56)
    $notePath.Dispose()
    $graphics.DrawString("再現イメージ", $smallFont, $whiteBrush, 1453, 866)

    $graphics.Flush([System.Drawing.Drawing2D.FlushIntention]::Sync)
    $bitmap.Save($outputPath, [System.Drawing.Imaging.ImageFormat]::Png)
}
finally {
    $smallFont.Dispose()
    $labelFont.Dispose()
    $badgeFont.Dispose()
    $subheadFont.Dispose()
    $headlineFont.Dispose()
    $shadowBrush.Dispose()
    $mutedBrush.Dispose()
    $creamBrush.Dispose()
    $whiteBrush.Dispose()
    $orangeBrush.Dispose()
    $headerBrush.Dispose()
    $background.Dispose()
    $graphics.Dispose()
    $bitmap.Dispose()
    $installed.Dispose()
}

$backgroundHash = (Get-FileHash -LiteralPath $backgroundPath -Algorithm SHA256).Hash.ToLowerInvariant()
$outputHash = (Get-FileHash -LiteralPath $outputPath -Algorithm SHA256).Hash.ToLowerInvariant()
$manifestPath = [System.IO.Path]::ChangeExtension($outputPath, ".manifest.json")
$manifest = [ordered]@{
    version = 1
    policy_version = $config.policy_version
    post_id = $post.post_id
    status = "pilot_not_authorized_for_publication"
    output_path = $post.visual_path
    width = $width
    height = $height
    alt_text = $post.alt_text
    exact_copy = [ordered]@{
        headline = "「書いたのに未提出」を防ぐ"
        subhead = "未確認 → 要対応 → 保管。提出が済むまでは真ん中から動かさない。"
        labels = @("未確認", "要対応", "保管")
        note = "買い足さず、封筒3枚からでも始められます"
    }
    provenance = [ordered]@{
        background_path = $post.background_path
        background_sha256 = $backgroundHash
        generated_scene_label = "再現イメージ"
        output_sha256 = $outputHash
    }
}
$manifest | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $manifestPath -Encoding UTF8

[pscustomobject]@{
    PostId = $post.post_id
    OutputPath = $outputPath
    ManifestPath = $manifestPath
    Width = $width
    Height = $height
    Sha256 = $outputHash
}

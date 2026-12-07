param(
    [string]$ConfigPath = "config\room-x-v3-premium-series.json",
    [string]$PostId = "all"
)

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$configFile = Join-Path $projectRoot $ConfigPath
$config = Get-Content -LiteralPath $configFile -Raw -Encoding UTF8 | ConvertFrom-Json
$posts = @($config.posts)
if ($PostId -ne "all") {
    $posts = @($posts | Where-Object { $_.post_id -eq $PostId })
    if ($posts.Count -eq 0) { throw "Premium series post was not found: $PostId" }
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
    param([System.Drawing.Graphics]$Graphics, [System.Drawing.Image]$Image, [int]$Width, [int]$Height)
    $scale = [Math]::Max($Width / $Image.Width, $Height / $Image.Height)
    $sourceWidth = $Width / $scale
    $sourceHeight = $Height / $scale
    $sourceX = ($Image.Width - $sourceWidth) / 2
    $sourceY = ($Image.Height - $sourceHeight) / 2
    $Graphics.DrawImage(
        $Image,
        (New-Object System.Drawing.RectangleF 0, 0, $Width, $Height),
        (New-Object System.Drawing.RectangleF $sourceX, $sourceY, $sourceWidth, $sourceHeight),
        [System.Drawing.GraphicsUnit]::Pixel
    )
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
    try {
        $format.Alignment = [System.Drawing.StringAlignment]::Center
        $format.LineAlignment = [System.Drawing.StringAlignment]::Center
        $format.Trimming = [System.Drawing.StringTrimming]::None
        $Graphics.DrawString($Text, $Font, $Brush, $Bounds, $format)
    }
    finally { $format.Dispose() }
}

$installed = New-Object System.Drawing.Text.InstalledFontCollection
$fontNames = @($installed.Families | ForEach-Object { $_.Name })
$headlineFamily = @("BIZ UDP明朝 Medium", "UD デジタル 教科書体 N", "Yu Mincho") |
    Where-Object { $fontNames -contains $_ } | Select-Object -First 1
$bodyFamily = @("BIZ UDPゴシック", "Yu Gothic UI", "Meiryo UI") |
    Where-Object { $fontNames -contains $_ } | Select-Object -First 1
if (-not $headlineFamily -or -not $bodyFamily) { throw "Japanese fonts are required." }

$width = [int]$config.canvas.width
$height = [int]$config.canvas.height
$ink = [System.Drawing.Color]::FromArgb(72, 58, 48)
$cream = [System.Drawing.Color]::FromArgb(255, 248, 232)
$terracotta = [System.Drawing.Color]::FromArgb(196, 91, 64)
$mustard = [System.Drawing.Color]::FromArgb(218, 164, 60)
$sage = [System.Drawing.Color]::FromArgb(128, 145, 91)
$blueGray = [System.Drawing.Color]::FromArgb(99, 121, 138)
$labelColors = @($sage, $mustard, $blueGray)
$results = @()

foreach ($post in $posts) {
    $backgroundFile = Join-Path $projectRoot $post.background_path
    if (-not (Test-Path -LiteralPath $backgroundFile -PathType Leaf)) {
        throw "Premium background is missing: $($post.background_path)"
    }
    $outputFile = Join-Path $projectRoot $post.output_path
    New-Item -ItemType Directory -Path (Split-Path -Parent $outputFile) -Force | Out-Null

    $bitmap = New-Object System.Drawing.Bitmap $width, $height
    $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
    $background = [System.Drawing.Image]::FromFile($backgroundFile)
    $graphics.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $graphics.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    $graphics.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
    $graphics.TextRenderingHint = [System.Drawing.Text.TextRenderingHint]::AntiAliasGridFit

    $inkBrush = New-Object System.Drawing.SolidBrush($ink)
    $creamBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(242, $cream))
    $terracottaBrush = New-Object System.Drawing.SolidBrush($terracotta)
    $mustardBrush = New-Object System.Drawing.SolidBrush($mustard)
    $whiteBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::White)
    $shadowBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(36, 72, 58, 48))
    $softPaperBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(224, $cream))
    $terracottaPen = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(180, $terracotta), 2.5)
    $softInkPen = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(88, $ink), 1.8)

    $headlineFont = New-Object System.Drawing.Font($headlineFamily, 56, [System.Drawing.FontStyle]::Bold, [System.Drawing.GraphicsUnit]::Pixel)
    $axesFont = New-Object System.Drawing.Font($bodyFamily, 28, [System.Drawing.FontStyle]::Bold, [System.Drawing.GraphicsUnit]::Pixel)
    $badgeFont = New-Object System.Drawing.Font($bodyFamily, 19, [System.Drawing.FontStyle]::Bold, [System.Drawing.GraphicsUnit]::Pixel)
    $stageFont = New-Object System.Drawing.Font($bodyFamily, 24, [System.Drawing.FontStyle]::Bold, [System.Drawing.GraphicsUnit]::Pixel)
    $numberFont = New-Object System.Drawing.Font($bodyFamily, 17, [System.Drawing.FontStyle]::Bold, [System.Drawing.GraphicsUnit]::Pixel)

    try {
        Draw-CoverImage -Graphics $graphics -Image $background -Width $width -Height $height

        $headerShadow = New-RoundedPath -X 39 -Y 31 -Width 1060 -Height 216 -Radius 30
        $graphics.FillPath($shadowBrush, $headerShadow)
        $headerShadow.Dispose()
        $header = New-RoundedPath -X 32 -Y 24 -Width 1060 -Height 216 -Radius 30
        $graphics.FillPath($creamBrush, $header)
        $graphics.DrawPath($terracottaPen, $header)
        $header.Dispose()

        $badge = New-RoundedPath -X 66 -Y 49 -Width 306 -Height 42 -Radius 21
        $graphics.FillPath($terracottaBrush, $badge)
        Draw-CenteredText -Graphics $graphics -Text $post.eyebrow -Font $badgeFont -Brush $whiteBrush -Bounds (New-Object System.Drawing.RectangleF 66, 49, 306, 42)
        $badge.Dispose()

        $graphics.DrawString($post.headline, $headlineFont, $inkBrush, 68, 98)
        $axesLine = [string]::Join("　／　", @($post.labels))
        $graphics.DrawString($axesLine, $axesFont, $inkBrush, 72, 176)
        $graphics.FillEllipse($mustardBrush, 1000, 55, 16, 16)
        $graphics.DrawArc($terracottaPen, 1025, 50, 34, 28, 12, 156)

        for ($i = 0; $i -lt 3; $i++) {
            $x = [int]$post.card_x[$i]
            $cardShadow = New-RoundedPath -X ($x + 4) -Y 805 -Width 224 -Height 70 -Radius 22
            $graphics.FillPath($shadowBrush, $cardShadow)
            $cardShadow.Dispose()
            $card = New-RoundedPath -X $x -Y 800 -Width 224 -Height 70 -Radius 22
            $graphics.FillPath($softPaperBrush, $card)
            $graphics.DrawPath($softInkPen, $card)
            $card.Dispose()
            $colorBrush = New-Object System.Drawing.SolidBrush($labelColors[$i])
            try {
                $number = New-RoundedPath -X ($x + 14) -Y 818 -Width 34 -Height 34 -Radius 17
                $graphics.FillPath($colorBrush, $number)
                Draw-CenteredText -Graphics $graphics -Text ([string]($i + 1)) -Font $numberFont -Brush $whiteBrush -Bounds (New-Object System.Drawing.RectangleF ($x + 14), 818, 34, 34)
                $number.Dispose()
            }
            finally { $colorBrush.Dispose() }
            Draw-CenteredText -Graphics $graphics -Text ([string]$post.labels[$i]) -Font $stageFont -Brush $inkBrush -Bounds (New-Object System.Drawing.RectangleF ($x + 52), 800, 162, 70)
        }

        $graphics.Flush([System.Drawing.Drawing2D.FlushIntention]::Sync)
        $bitmap.Save($outputFile, [System.Drawing.Imaging.ImageFormat]::Png)
    }
    finally {
        $numberFont.Dispose()
        $stageFont.Dispose()
        $badgeFont.Dispose()
        $axesFont.Dispose()
        $headlineFont.Dispose()
        $softInkPen.Dispose()
        $terracottaPen.Dispose()
        $softPaperBrush.Dispose()
        $shadowBrush.Dispose()
        $whiteBrush.Dispose()
        $mustardBrush.Dispose()
        $terracottaBrush.Dispose()
        $creamBrush.Dispose()
        $inkBrush.Dispose()
        $background.Dispose()
        $graphics.Dispose()
        $bitmap.Dispose()
    }

    $backgroundHash = (Get-FileHash -LiteralPath $backgroundFile -Algorithm SHA256).Hash.ToLowerInvariant()
    $outputHash = (Get-FileHash -LiteralPath $outputFile -Algorithm SHA256).Hash.ToLowerInvariant()
    $manifestPath = [System.IO.Path]::ChangeExtension($outputFile, ".manifest.json")
    $manifest = [ordered]@{
        version = 1
        post_id = $post.post_id
        theme = $post.theme
        status = $config.status
        visual_mode = $config.visual_mode
        audience = $config.audience
        speaker_identity = $config.speaker_identity
        output_path = $post.output_path
        width = $width
        height = $height
        alt_text = $post.alt_text
        exact_copy = [ordered]@{
            headline = $post.headline
            labels = @($post.labels)
        }
        provenance = [ordered]@{
            generation_mode = "built-in image_gen"
            generated_text_in_background = $false
            background_path = $post.background_path
            background_sha256 = $backgroundHash
            renderer = "scripts/build-room-x-v3-premium-series.ps1"
            output_sha256 = $outputHash
        }
    }
    $manifest | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $manifestPath -Encoding UTF8
    $results += [pscustomobject]@{
        PostId = $post.post_id
        OutputPath = $outputFile
        ManifestPath = $manifestPath
        Width = $width
        Height = $height
        Sha256 = $outputHash
    }
}

$installed.Dispose()
$results

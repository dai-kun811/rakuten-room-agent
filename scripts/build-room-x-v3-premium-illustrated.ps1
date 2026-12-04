param(
    [string]$BackgroundPath = "assets\x-v3\backgrounds\nursery-print-premium-illustration.png",
    [string]$OutputPath = "assets\x-v3\pilots\nursery-print-3way-premium-illustrated.png",
    [ValidateSet("Parent", "Papa")]
    [string]$Persona = "Parent"
)

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$backgroundFile = Join-Path $projectRoot $BackgroundPath
$outputFile = Join-Path $projectRoot $OutputPath
New-Item -ItemType Directory -Path (Split-Path -Parent $outputFile) -Force | Out-Null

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

$width = 1600
$height = 900
$bitmap = New-Object System.Drawing.Bitmap $width, $height
$graphics = [System.Drawing.Graphics]::FromImage($bitmap)
$background = [System.Drawing.Image]::FromFile($backgroundFile)
$graphics.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
$graphics.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
$graphics.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
$graphics.TextRenderingHint = [System.Drawing.Text.TextRenderingHint]::AntiAliasGridFit

$ink = [System.Drawing.Color]::FromArgb(72, 58, 48)
$cream = [System.Drawing.Color]::FromArgb(255, 248, 232)
$terracotta = [System.Drawing.Color]::FromArgb(196, 91, 64)
$mustard = [System.Drawing.Color]::FromArgb(218, 164, 60)
$sage = [System.Drawing.Color]::FromArgb(128, 145, 91)
$blueGray = [System.Drawing.Color]::FromArgb(99, 121, 138)
$white = [System.Drawing.Color]::White

$inkBrush = New-Object System.Drawing.SolidBrush($ink)
$creamBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(242, $cream))
$terracottaBrush = New-Object System.Drawing.SolidBrush($terracotta)
$mustardBrush = New-Object System.Drawing.SolidBrush($mustard)
$sageBrush = New-Object System.Drawing.SolidBrush($sage)
$blueGrayBrush = New-Object System.Drawing.SolidBrush($blueGray)
$whiteBrush = New-Object System.Drawing.SolidBrush($white)
$shadowBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(36, 72, 58, 48))
$softPaperBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(224, $cream))
$terracottaPen = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(180, $terracotta), 2.5)
$softInkPen = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(88, $ink), 1.8)

$headlineFont = New-Object System.Drawing.Font($headlineFamily, 58, [System.Drawing.FontStyle]::Bold, [System.Drawing.GraphicsUnit]::Pixel)
$routeFont = New-Object System.Drawing.Font($bodyFamily, 31, [System.Drawing.FontStyle]::Bold, [System.Drawing.GraphicsUnit]::Pixel)
$badgeFont = New-Object System.Drawing.Font($bodyFamily, 19, [System.Drawing.FontStyle]::Bold, [System.Drawing.GraphicsUnit]::Pixel)
$labelFont = New-Object System.Drawing.Font($bodyFamily, 21, [System.Drawing.FontStyle]::Bold, [System.Drawing.GraphicsUnit]::Pixel)
$stageFont = New-Object System.Drawing.Font($bodyFamily, 25, [System.Drawing.FontStyle]::Bold, [System.Drawing.GraphicsUnit]::Pixel)
$smallFont = New-Object System.Drawing.Font($bodyFamily, 16, [System.Drawing.FontStyle]::Regular, [System.Drawing.GraphicsUnit]::Pixel)
$noteFont = New-Object System.Drawing.Font($bodyFamily, 20, [System.Drawing.FontStyle]::Regular, [System.Drawing.GraphicsUnit]::Pixel)
$numberFont = New-Object System.Drawing.Font($bodyFamily, 17, [System.Drawing.FontStyle]::Bold, [System.Drawing.GraphicsUnit]::Pixel)

try {
    Draw-CoverImage -Graphics $graphics -Image $background -Width $width -Height $height

    # A translucent paper panel preserves the gouache texture while securing mobile legibility.
    $headerShadow = New-RoundedPath -X 39 -Y 31 -Width 1030 -Height 216 -Radius 30
    $graphics.FillPath($shadowBrush, $headerShadow)
    $headerShadow.Dispose()
    $header = New-RoundedPath -X 32 -Y 24 -Width 1030 -Height 216 -Radius 30
    $graphics.FillPath($creamBrush, $header)
    $graphics.DrawPath($terracottaPen, $header)
    $header.Dispose()

    $badge = New-RoundedPath -X 66 -Y 49 -Width 306 -Height 42 -Radius 21
    $graphics.FillPath($terracottaBrush, $badge)
    Draw-CenteredText -Graphics $graphics -Text "園プリント｜提出忘れ対策" -Font $badgeFont -Brush $whiteBrush -Bounds (New-Object System.Drawing.RectangleF 66, 49, 306, 42)
    $badge.Dispose()

    $graphics.DrawString("「書いたのに未提出」を防ぐ", $headlineFont, $inkBrush, 68, 98)
    $graphics.DrawString("未確認 → 要対応 → 保管", $routeFont, $inkBrush, 72, 173)
    $graphics.FillEllipse($mustardBrush, 970, 55, 16, 16)
    $graphics.DrawArc($terracottaPen, 995, 50, 34, 28, 12, 156)

    $before = New-RoundedPath -X 50 -Y 270 -Width 302 -Height 46 -Radius 23
    $after = New-RoundedPath -X 820 -Y 270 -Width 332 -Height 46 -Radius 23
    $graphics.FillPath($terracottaBrush, $before)
    $graphics.FillPath($sageBrush, $after)
    Draw-CenteredText -Graphics $graphics -Text "BEFORE｜探す時間" -Font $badgeFont -Brush $whiteBrush -Bounds (New-Object System.Drawing.RectangleF 50, 270, 302, 46)
    Draw-CenteredText -Graphics $graphics -Text "AFTER｜置く場所が決まる" -Font $badgeFont -Brush $whiteBrush -Bounds (New-Object System.Drawing.RectangleF 820, 270, 332, 46)
    $before.Dispose()
    $after.Dispose()

    # Three editorial label cards sit on the illustrated organizers without hiding the hand-painted scene.
    $stages = @(
        @{X = 826; Brush = $sageBrush; Number = "1"; Title = "未確認"; Caption = "まずここ"},
        @{X = 1082; Brush = $mustardBrush; Number = "2"; Title = "要対応"; Caption = "記入・提出"},
        @{X = 1338; Brush = $blueGrayBrush; Number = "3"; Title = "保管"; Caption = "終わったら"}
    )
    foreach ($stage in $stages) {
        $cardShadow = New-RoundedPath -X ($stage.X + 4) -Y 779 -Width 224 -Height 92 -Radius 24
        $graphics.FillPath($shadowBrush, $cardShadow)
        $cardShadow.Dispose()
        $card = New-RoundedPath -X $stage.X -Y 774 -Width 224 -Height 92 -Radius 24
        $graphics.FillPath($softPaperBrush, $card)
        $graphics.DrawPath($softInkPen, $card)
        $card.Dispose()
        $number = New-RoundedPath -X ($stage.X + 14) -Y 787 -Width 34 -Height 34 -Radius 17
        $graphics.FillPath($stage.Brush, $number)
        Draw-CenteredText -Graphics $graphics -Text $stage.Number -Font $numberFont -Brush $whiteBrush -Bounds (New-Object System.Drawing.RectangleF ($stage.X + 14), 787, 34, 34)
        $number.Dispose()
        $graphics.DrawString($stage.Title, $stageFont, $inkBrush, $stage.X + 18, 824)
        $graphics.DrawString($stage.Caption, $smallFont, $inkBrush, $stage.X + 122, 832)
    }

    $noteShadow = New-RoundedPath -X 1018 -Y 214 -Width 516 -Height 52 -Radius 24
    $graphics.FillPath($shadowBrush, $noteShadow)
    $noteShadow.Dispose()
    $note = New-RoundedPath -X 1012 -Y 208 -Width 516 -Height 52 -Radius 24
    $graphics.FillPath($creamBrush, $note)
    $graphics.DrawPath($terracottaPen, $note)
    Draw-CenteredText -Graphics $graphics -Text "買い足し不要。封筒3枚でも始められます" -Font $noteFont -Brush $inkBrush -Bounds (New-Object System.Drawing.RectangleF 1024, 208, 492, 52)
    $note.Dispose()

    $graphics.DrawString("再現イメージ", $smallFont, $inkBrush, 1482, 877)

    $graphics.Flush([System.Drawing.Drawing2D.FlushIntention]::Sync)
    $bitmap.Save($outputFile, [System.Drawing.Imaging.ImageFormat]::Png)
}
finally {
    $numberFont.Dispose()
    $noteFont.Dispose()
    $smallFont.Dispose()
    $stageFont.Dispose()
    $labelFont.Dispose()
    $badgeFont.Dispose()
    $routeFont.Dispose()
    $headlineFont.Dispose()
    $softInkPen.Dispose()
    $terracottaPen.Dispose()
    $softPaperBrush.Dispose()
    $shadowBrush.Dispose()
    $whiteBrush.Dispose()
    $blueGrayBrush.Dispose()
    $sageBrush.Dispose()
    $mustardBrush.Dispose()
    $terracottaBrush.Dispose()
    $creamBrush.Dispose()
    $inkBrush.Dispose()
    $background.Dispose()
    $graphics.Dispose()
    $bitmap.Dispose()
    $installed.Dispose()
}

$backgroundHash = (Get-FileHash -LiteralPath $backgroundFile -Algorithm SHA256).Hash.ToLowerInvariant()
$outputHash = (Get-FileHash -LiteralPath $outputFile -Algorithm SHA256).Hash.ToLowerInvariant()
$manifestPath = [System.IO.Path]::ChangeExtension($outputFile, ".manifest.json")
$visualMode = if ($Persona -eq "Papa") { "premium_editorial_gouache_papa" } else { "premium_editorial_gouache_illustration" }
$speakerIdentity = if ($Persona -eq "Papa") { "4歳前後の子を育てる父親" } else { "2〜5歳児を育てる保護者" }
$manifest = [ordered]@{
    version = 1
    post_id = "proof-01-nursery-print"
    design_role = "professional_art_director"
    visual_mode = $visualMode
    speaker_identity = $speakerIdentity
    audience = "2〜5歳児の登園準備・提出物を管理する忙しい保護者"
    objective = "上質な親近感、1秒理解、保存して再現できる実用性"
    output_path = $OutputPath
    width = $width
    height = $height
    status = "pilot_not_authorized_for_publication"
    alt_text = "左は園プリントを探して困る父親、右は子どもと一緒に未確認・要対応・保管の3つへ分けて安心する場面のイラスト。"
    exact_copy = [ordered]@{
        headline = "「書いたのに未提出」を防ぐ"
        route = "未確認 → 要対応 → 保管"
        labels = @("未確認", "要対応", "保管")
        stages = @("未確認｜まずここ", "要対応｜記入・提出", "保管｜終わったら")
        note = "買い足し不要。封筒3枚でも始められます"
    }
    design_system = [ordered]@{
        palette = @("warm cream", "terracotta", "muted mustard", "sage", "dusty blue-gray", "warm brown")
        headline_font = $headlineFamily
        body_font = $bodyFamily
        medium = "gouache and colored pencil on textured paper"
        avoid = @("clip art", "flat corporate vector", "uniform heavy outline", "template look")
    }
    provenance = [ordered]@{
        generation_mode = "built-in image_gen"
        persona = $Persona.ToLowerInvariant()
        background_path = $BackgroundPath
        background_sha256 = $backgroundHash
        renderer = "scripts/build-room-x-v3-premium-illustrated.ps1"
        output_sha256 = $outputHash
        generated_text_in_background = $false
    }
}
$manifest | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $manifestPath -Encoding UTF8

[pscustomobject]@{
    OutputPath = $outputFile
    ManifestPath = $manifestPath
    Width = $width
    Height = $height
    Sha256 = $outputHash
}

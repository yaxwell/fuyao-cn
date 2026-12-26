# 扶摇 Windows 屏幕捕捉脚本（系统自带 PowerShell + .NET，无需安装任何第三方组件）
# 用法：powershell -NoProfile -ExecutionPolicy Bypass -File win_capture.ps1 -OutPath C:\temp\shot.jpg -MaxEdge 1280 -Quality 82
param(
    [Parameter(Mandatory=$true)][string]$OutPath,
    [int]$MaxEdge = 1280,
    [int]$Quality = 82
)

$ErrorActionPreference = "Stop"
try {
    Add-Type -AssemblyName System.Windows.Forms
    Add-Type -AssemblyName System.Drawing

    # 声明 DPI 感知，避免高缩放屏只截到部分画面
    try {
        Add-Type @"
using System;
using System.Runtime.InteropServices;
public class FuyaoDpi {
    [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
}
"@
        [FuyaoDpi]::SetProcessDPIAware() | Out-Null
    } catch { }

    $bounds = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
    $bitmap = New-Object System.Drawing.Bitmap($bounds.Width, $bounds.Height)
    $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
    $graphics.CopyFromScreen($bounds.Location, [System.Drawing.Point]::Empty, $bounds.Size)
    $graphics.Dispose()

    # 等比缩放到最长边 MaxEdge
    $w = $bounds.Width
    $h = $bounds.Height
    $edge = [Math]::Max($w, $h)
    if ($MaxEdge -gt 0 -and $edge -gt $MaxEdge) {
        $ratio = $MaxEdge / [double]$edge
        $nw = [int][Math]::Round($w * $ratio)
        $nh = [int][Math]::Round($h * $ratio)
        $small = New-Object System.Drawing.Bitmap($nw, $nh)
        $g2 = [System.Drawing.Graphics]::FromImage($small)
        $g2.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
        $g2.DrawImage($bitmap, 0, 0, $nw, $nh)
        $g2.Dispose()
        $bitmap.Dispose()
        $bitmap = $small
        $w = $nw
        $h = $nh
    }

    $codec = [System.Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() |
        Where-Object { $_.MimeType -eq "image/jpeg" } | Select-Object -First 1
    $params = New-Object System.Drawing.Imaging.EncoderParameters(1)
    $params.Param[0] = New-Object System.Drawing.Imaging.EncoderParameter(
        [System.Drawing.Imaging.Encoder]::Quality, [long]$Quality)
    $bitmap.Save($OutPath, $codec, $params)
    $bitmap.Dispose()

    $result = @{
        width = $w
        height = $h
        x = $bounds.X
        y = $bounds.Y
        w = $bounds.Width
        h = $bounds.Height
    } | ConvertTo-Json -Compress
    Write-Output $result
    exit 0
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
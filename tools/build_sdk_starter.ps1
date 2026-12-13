# 打包插件开发包：SDK + 示例 + 文档 → dist/plugin-sdk-starter-vX.zip
#
# 用法（项目根目录）：
#   pwsh -File tools/build_sdk_starter.ps1
#
# 内容有改动后重跑即可，输出会覆盖同名 zip。

$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
$version = '1.0.0'
$stage = Join-Path $root '.build\plugin-sdk-starter'
$outDir = Join-Path $root 'dist'
$zip = Join-Path $outDir "plugin-sdk-starter-v$version.zip"

Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $stage | Out-Null
New-Item -ItemType Directory -Force -Path "$stage\sdk" | Out-Null
New-Item -ItemType Directory -Force -Path "$stage\examples" | Out-Null
New-Item -ItemType Directory -Force -Path $outDir | Out-Null

# 顶层文档
Copy-Item "$root\backend\sdk\QUICKSTART.md" "$stage\QUICKSTART.md"
Copy-Item "$root\docs\PLUGIN_SDK.md" "$stage\PLUGIN_SDK.md"
Copy-Item "$root\backend\sdk\LICENSE" "$stage\LICENSE"

# SDK 源码
Copy-Item "$root\backend\sdk\python\*" "$stage\sdk" -Recurse -Force

# 示例插件（带上各自的单测示例；打包时排除缓存）
Copy-Item "$root\backend\plugins\demo-sdk" "$stage\examples\demo-sdk" -Recurse -Force
Copy-Item "$root\backend\plugins\echo-bot" "$stage\examples\echo-bot" -Recurse -Force
Get-ChildItem $stage -Recurse -Directory -Filter "__pycache__" |
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

Remove-Item $zip -Force -ErrorAction SilentlyContinue
Compress-Archive -Path "$stage\*" -DestinationPath $zip -CompressionLevel Optimal

$size = [math]::Round((Get-Item $zip).Length / 1KB, 1)
Write-Host ""
Write-Host "已生成: $zip  ($size KB)" -ForegroundColor Green
Write-Host ""
Write-Host "包内结构："
Get-ChildItem $stage -Recurse -File |
    ForEach-Object { "  " + $_.FullName.Substring($stage.Length + 1) } |
    Sort-Object

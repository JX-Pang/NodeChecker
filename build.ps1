$ErrorActionPreference = "Stop"

$proj = $PSScriptRoot
$desktop = [Environment]::GetFolderPath('Desktop')
$targetDir = Join-Path $desktop "NodeChecker"
$pyi = Join-Path $proj ".venv\Scripts\pyinstaller.exe"

Write-Host "=== 1. CHECK PREREQUISITES ==="
if (-not (Test-Path $pyi)) { throw "pyinstaller not found: $pyi" }
if (-not (Test-Path (Join-Path $proj "bin\mihomo.exe"))) { throw "bin\mihomo.exe missing" }
if (-not (Test-Path (Join-Path $proj "assets\app.ico"))) { throw "assets\app.ico missing" }

Write-Host "=== 2. CLEAN PREVIOUS BUILD ==="
Remove-Item -Path (Join-Path $proj "build") -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -Path (Join-Path $proj "dist") -Recurse -Force -ErrorAction SilentlyContinue

Write-Host "=== 3. RUN PYINSTALLER (--onedir, --noconsole) ==="
Push-Location $proj
try {
    & $pyi `
        --noconfirm `
        --clean `
        --onedir `
        --windowed `
        --name "NodeChecker" `
        --icon "assets\app.ico" `
        --add-data "ui;ui" `
        --add-data "bin\mihomo.exe;bin" `
        --hidden-import "webview.platforms.edgechromium" `
        --hidden-import "webview.platforms.winforms" `
        --hidden-import "clr_loader" `
        --hidden-import "pythonnet" `
        --collect-all "webview" `
        "app.py"
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit $LASTEXITCODE" }
} finally {
    Pop-Location
}

Write-Host "=== 4. DEPLOY PORTABLE FOLDER TO DESKTOP ==="
if (Test-Path $targetDir) {
    Remove-Item -Path $targetDir -Recurse -Force
}
Copy-Item -Path (Join-Path $proj "dist\NodeChecker") -Destination $targetDir -Recurse -Force

# Write concise Chinese README
$readme = @"
NodeChecker — 机场节点 AI 可用性与网络性能检测工具（绿色免安装版）
====================================================================

使用方法：
1. 双击本文件夹内的 NodeChecker.exe 即可启动（无需安装、无需管理员权限）。
2. 程序启动后会自动只读扫描本机 FlClash 已导入的机场配置。
   也可以点击右上角“导入 YAML”或“导入订阅链接”（链接仅在内存中解析，不写盘）。
3. 勾选要测试的机场与服务（Gemini / OpenAI / Claude / MS Copilot / GH Copilot），
   选择模式（快速 / 均衡 / 完整）后点击“开始检测”。
4. 点击表格任意一行可查看该节点的完整诊断详情；顶部可按服务/丢包/倍率筛选并排序。
5. 支持一键导出：脱敏 HTML 报告、CSV 表格、FlClash 优选策略组 YAML 片段。

安全与隐私说明：
- 内置官方开源 mihomo 内核（v1.19.36），运行时仅监听随机 127.0.0.1 高端口，
  不会修改系统代理、不开启 TUN、不会修改你原有的 FlClash 配置。
- 临时配置文件写入 %LOCALAPPDATA%\NodeChecker\temp\，任务结束/停止/关窗后自动清理。
- 历史报告保存在 %LOCALAPPDATA%\NodeChecker\reports\，已自动脱敏（不含订阅链接、
  密码、UUID、密钥或完整节点服务器域名）。

常见问题：
- 若首次打开被 Windows SmartScreen 拦截，点击“更多信息” -> “仍要运行”即可。
- 本程序不包含任何个人机场数据，可放心拷贝给其他 Windows 10/11 电脑使用
  （需系统自带 Edge WebView2 运行时，Windows 10/11 通常已预装）。
- 如某个节点在未登录检测中显示“可用”，但登录账号后仍提示地区未开放，
  请检查该账号自身的归属国家/地区设置或浏览器定位与缓存。

第三方组件说明：
- _internal\bin\mihomo.exe 为未经修改的官方 MetaCubeX/mihomo v1.19.36 原版发布文件，
  遵循 GPL-3.0 开源协议，源代码与发布页见：
  https://github.com/MetaCubeX/mihomo/releases/tag/v1.19.36
  （原始官方压缩包 SHA256: DB4F54DE11EBC2E8DCFEB1FE5BEE722A4CDCAFE66C5F79FC652A55AD98911609）
"@
[System.IO.File]::WriteAllText((Join-Path $targetDir "使用说明.txt"), $readme, [System.Text.Encoding]::UTF8)

$sizeMB = [math]::Round(((Get-ChildItem $targetDir -Recurse -File | Measure-Object -Property Length -Sum).Sum / 1MB), 1)
Write-Host "=== DONE! ==="
Write-Host "Output folder: $targetDir"
Write-Host "Total size: $sizeMB MB"
Get-ChildItem $targetDir | Select-Object Name, Length | Format-Table -AutoSize

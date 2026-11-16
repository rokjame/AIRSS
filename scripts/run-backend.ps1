$ErrorActionPreference = "Stop"
try {
    try { [Console]::Title = "AIRSS Backend [Port 8080]" } catch {}
    $rootDir = (Get-Item "$PSScriptRoot\..").FullName
    $dataDir = "$rootDir\.tmpdata\dev"
    $env:AIRSS_CORS_ORIGINS = "*"
    $env:PYTHONPATH = "$rootDir"
    Set-Location "$rootDir"

    Write-Host "==========================================================" -ForegroundColor DarkCyan
    Write-Host "                AIRSS 后端服务 (Port 8080)" -ForegroundColor Cyan
    Write-Host "==========================================================" -ForegroundColor DarkCyan
    Write-Host "工作目录: $rootDir" -ForegroundColor Gray
    Write-Host "数据目录: $dataDir" -ForegroundColor Gray
    Write-Host "监听地址: http://0.0.0.0:8080 (支持局域网访问)" -ForegroundColor Gray
    Write-Host "==========================================================" -ForegroundColor DarkCyan
    Write-Host ""

    & "C:\Users\rokja\miniforge3\envs\airss\python.exe" -m airss.main --data-dir "$dataDir" --host 0.0.0.0 --port 8080 --no-cookie-secure
} catch {
    $_ | Out-File "$PSScriptRoot\..\backend_err.txt" -Encoding utf8
    Write-Error $_
    Read-Host "按回车退出"
}

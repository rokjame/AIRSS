try { [Console]::Title = "AIRSS Frontend [Port 5173]" } catch {}
$rootDir = (Get-Item "$PSScriptRoot\..").FullName
Set-Location "$rootDir\frontend"

Write-Host "==========================================================" -ForegroundColor DarkGreen
Write-Host "                AIRSS 前端开发服务 (Port 5173)" -ForegroundColor Green
Write-Host "==========================================================" -ForegroundColor DarkGreen
Write-Host "前端目录: $rootDir\frontend" -ForegroundColor Gray
Write-Host "监听地址: http://0.0.0.0:5173 (支持局域网访问)" -ForegroundColor Gray
Write-Host "API 代理: http://127.0.0.1:8080" -ForegroundColor Gray
Write-Host "==========================================================" -ForegroundColor DarkGreen
Write-Host ""

npm run dev -- --host 0.0.0.0 --port 5173

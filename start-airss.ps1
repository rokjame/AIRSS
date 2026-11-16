# AIRSS 系统跨终端启动脚本
$rootDir = $PSScriptRoot

Write-Host "==========================================================" -ForegroundColor DarkCyan
Write-Host "                AIRSS 启动服务 (新终端窗口)" -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor DarkCyan
Write-Host ""

# 检查是否有残留端口占用并提示
$port8080 = Get-NetTCPConnection -LocalPort 8080 -ErrorAction SilentlyContinue
$port5173 = Get-NetTCPConnection -LocalPort 5173 -ErrorAction SilentlyContinue
if ($port8080) {
    Write-Host "[提示] 端口 8080 已被占用 (PID: $($port8080[0].OwningProcess))" -ForegroundColor Yellow
}
if ($port5173) {
    Write-Host "[提示] 端口 5173 已被占用 (PID: $($port5173[0].OwningProcess))" -ForegroundColor Yellow
}

# 启动后端独立窗口
Write-Host "[1/2] 正在启动后端服务终端窗口 (Port 8080)..." -ForegroundColor Cyan
Start-Process powershell.exe -ArgumentList @("-NoExit", "-ExecutionPolicy", "Bypass", "-File", "$rootDir\scripts\run-backend.ps1")

# 启动前端独立窗口
Write-Host "[2/2] 正在启动前端服务终端窗口 (Port 5173)..." -ForegroundColor Green
Start-Process powershell.exe -ArgumentList @("-NoExit", "-ExecutionPolicy", "Bypass", "-File", "$rootDir\scripts\run-frontend.ps1")

Start-Sleep -Seconds 3

Write-Host ""
Write-Host "==========================================================" -ForegroundColor DarkCyan
Write-Host "            AIRSS 服务已在新终端窗口成功启动！" -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor DarkCyan
Write-Host "本地访问地址:" -ForegroundColor White
Write-Host "  - 前端阅读界面 (推荐): http://localhost:5173" -ForegroundColor Yellow
Write-Host "  - 生产整合服务:         http://localhost:8080" -ForegroundColor Yellow
Write-Host ""
Write-Host "局域网访问地址 (手机/平板/同局域网设备):" -ForegroundColor White
Write-Host "  - WLAN 2:  http://192.168.1.13:5173  或  http://192.168.1.13:8080" -ForegroundColor Yellow
Write-Host "  - WLAN:    http://192.168.2.147:5173 或  http://192.168.2.147:8080" -ForegroundColor Yellow
Write-Host ""
Write-Host "管理员账号: rokjame@gmail.com" -ForegroundColor Gray
Write-Host "==========================================================" -ForegroundColor DarkCyan

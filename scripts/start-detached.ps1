<#
  AIRSS 后台启动（脱离终端）

  和 start-airss.bat 的区别：那两个 cmd 窗口是当前终端（或 CodeBuddy）的子进程，
  笔记本进入现代待机、或者终端窗口被关掉时，Windows 会给控制台进程组发
  CTRL_CLOSE_EVENT，把后端和前端一起杀掉。

  这里改用 WMI 的 Win32_Process.Create 拉起，父进程是 WmiPrvSE 而不是终端，
  不在终端的作业对象里，关窗口、锁屏待机都不会带走它们。

  用法：
    powershell -ExecutionPolicy Bypass -File scripts\start-detached.ps1
    powershell -ExecutionPolicy Bypass -File scripts\start-detached.ps1 -Stop
#>
param(
  [switch]$Stop
)

$ErrorActionPreference = "Stop"
$rootDir = (Get-Item "$PSScriptRoot\..").FullName
$logsDir = Join-Path $rootDir "logs"

function Test-Port([int]$Port) {
  return [bool](Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue)
}

function Stop-AirssProcess {
  $killed = @()
  Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='node.exe'" |
    Where-Object { $_.CommandLine -like '*airss.main*' -or $_.CommandLine -like '*vite/bin/vite.js*' } |
    ForEach-Object {
      Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
      $killed += $_.ProcessId
    }
  return $killed
}

if ($Stop) {
  $killed = Stop-AirssProcess
  if ($killed.Count -gt 0) {
    Write-Host "已停止: $($killed -join ', ')" -ForegroundColor Yellow
  } else {
    Write-Host "没有正在运行的 AIRSS 服务" -ForegroundColor Gray
  }
  exit 0
}

if (-not (Test-Path $logsDir)) { New-Item -ItemType Directory -Path $logsDir | Out-Null }

$targets = @(
  @{ Name = "后端 (8080)"; Port = 8080; Script = (Join-Path $PSScriptRoot "run-backend-silent.bat") },
  @{ Name = "前端 (5173)"; Port = 5173; Script = (Join-Path $PSScriptRoot "run-frontend-silent.bat") }
)

foreach ($t in $targets) {
  if (Test-Port $t.Port) {
    Write-Host "[跳过] $($t.Name) 已在监听" -ForegroundColor DarkGray
    continue
  }

  $cmdLine = 'cmd.exe /c "' + $t.Script + '"'
  $result = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmdLine }

  if ($result.ReturnValue -eq 0) {
    Write-Host "[启动] $($t.Name)  PID $($result.ProcessId)" -ForegroundColor Green
  } else {
    Write-Host "[失败] $($t.Name)  ReturnValue=$($result.ReturnValue)" -ForegroundColor Red
  }
}

Start-Sleep -Seconds 5

Write-Host ""
foreach ($t in $targets) {
  $ok = Test-Port $t.Port
  $state = if ($ok) { "监听中" } else { "未监听" }
  $color = if ($ok) { "Green" } else { "Red" }
  Write-Host "  $($t.Name): $state" -ForegroundColor $color
}
Write-Host ""
Write-Host "日志: $logsDir\backend.out.log / frontend.out.log" -ForegroundColor Gray
Write-Host "这些进程不挂在终端下，关闭窗口或锁屏待机不会带走它们。" -ForegroundColor Gray

# 一键拉起 Docker 版公文 Agent（Windows 侧入口）
# 用法：右键“使用 PowerShell 运行”，或在项目根执行  powershell -File docker-up.ps1

$ErrorActionPreference = "Stop"
$project = Split-Path -Parent $MyInvocation.MyCommand.Path
$wslDistro = "Ubuntu-24.04"

function Assert-WslOk {
    wsl -d $wslDistro -u root -- echo ok > $null 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "无法启动 WSL 发行版 $wslDistro，请先安装：wsl --install -d Ubuntu-24.04"
    }
}

function Ensure-Ollama {
    # 容器要访问 Windows 上的 Ollama，必须监听 0.0.0.0
    $host1434 = [Environment]::GetEnvironmentVariable("OLLAMA_HOST", "User")
    if ($host1434 -ne "0.0.0.0:11434") {
        [Environment]::SetEnvironmentVariable("OLLAMA_HOST", "0.0.0.0:11434", "User")
        Get-Process | Where-Object { $_.ProcessName -like "ollama*" } | Stop-Process -Force -ErrorAction SilentlyContinue
        Start-Sleep 3
        $env:OLLAMA_HOST = "0.0.0.0:11434"
    }
    $running = Get-Process -Name "ollama app" -ErrorAction SilentlyContinue
    if (-not $running) {
        Start-Process "$env:LOCALAPPDATA\Programs\Ollama\ollama app.exe" -WindowStyle Hidden
        Start-Sleep 6
    }
    try {
        Invoke-RestMethod "http://127.0.0.1:11434/api/tags" -TimeoutSec 8 | Out-Null
        Write-Host "[ok] Ollama 已就绪"
    } catch {
        Write-Warning "Ollama 未响应，请先安装并启动 Ollama：https://ollama.com/download"
    }
}

Assert-WslOk
Ensure-Ollama

# WSL 空闲会自动关机，导致容器被杀；留一个常驻进程把虚拟机撑住
$alive = Get-Process -Name "wsl" -ErrorAction SilentlyContinue
if (-not $alive) {
    Start-Process wsl -ArgumentList "-d", $wslDistro, "-u", "root", "--", "sleep", "infinity" -WindowStyle Hidden
    Start-Sleep 3
}

# 项目在 Windows 盘上，WSL 里用 /mnt/<盘符>/... 访问
$wslPath = "/mnt/" + $project.Substring(0, 1).ToLower() + ($project.Substring(2).Replace("\", "/")) + "/"

Write-Host "启动容器（首次会构建镜像，约 2-3 分钟）…"
wsl -d $wslDistro -u root -- bash -c "cd '$wslPath' && docker compose up -d --build 2>&1 | tail -6"

Write-Host "等待服务就绪…"
for ($i = 0; $i -lt 30; $i++) {
    try {
        $meta = Invoke-RestMethod "http://127.0.0.1:8000/api/meta" -TimeoutSec 5
        Write-Host "[ok] 服务已启动：http://127.0.0.1:8000/"
        Write-Host ("    模型 {0} | 向量库 {1}" -f $meta.model, $meta.vector.active)
        break
    } catch {
        Start-Sleep 3
    }
}
# 停止 Docker 版公文 Agent（保留数据库数据卷）
$project = Split-Path -Parent $MyInvocation.MyCommand.Path
$wslPath = "/mnt/" + $project.Substring(0, 1).ToLower() + ($project.Substring(2).Replace("\", "/")) + "/"
wsl -d Ubuntu-24.04 -u root -- bash -c "cd '$wslPath' && docker compose down"
Write-Host "已停止（数据卷 pgdata 仍保留，下次 up 无需重新入库）"
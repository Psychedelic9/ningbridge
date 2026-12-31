#Requires -Version 5.1
# Read-only. No remote commands except these fixed status queries on the configured host.
param([switch]$LocalOnly)
$ErrorActionPreference='Stop'
$flag=0
$root=Split-Path -Parent $PSScriptRoot
$folder=Join-Path $root '配对资料'
$port=21118
Write-Host '我的远程连接  /  本机' -ForegroundColor Cyan
foreach ($name in @('PersonalRemoteET','RustDesk')) {
    $s=Get-Service -Name $name -ErrorAction SilentlyContinue
    if($s -and $s.Status -eq 'Running' -and $s.StartType -eq 'Automatic') {
        Write-Host "  $name 已运行，开机自启" -ForegroundColor Green
    } else {
        Write-Host "  $name 未运行或未开启自启" -ForegroundColor Yellow
        $flag=1
    }
}
$nic=Get-NetIPAddress -AddressFamily IPv4 -IPAddress '10.203.85.11' -ErrorAction SilentlyContinue
$portOwner=Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue|Select-Object -First 1
if($nic -and $portOwner -and (Get-Process -Id $portOwner.OwningProcess -ErrorAction SilentlyContinue).ProcessName -eq 'rustdesk') {
    Write-Host '  Windows 直连地址为 10.203.85.11:21118，RustDesk 正在监听' -ForegroundColor Green
} else {
    Write-Host '  请检查虚拟网卡及 RustDesk 的直接 IP 访问开关' -ForegroundColor Yellow
    $flag=1
}
try {
    $cli=Join-Path $env:ProgramFiles 'PersonalRemote\easytier-cli.exe'
    $routes=(& $cli -p 127.0.0.1:15888 -o json peer 2>$null|Out-String|ConvertFrom-Json)
    $node=$routes|Where-Object {$_.hostname -eq 'bridge-discovery' -and $_.cost -eq 'p2p'}|Select-Object -First 1
    if($node) {
        Write-Host "  专网发现节点在线，往返约 $($node.lat_ms) ms。该数值只代表到发现节点的延时。"
    } else {
        Write-Host '  专网发现节点未连通' -ForegroundColor Yellow
        $flag=1
    }
    foreach($p in @(@('手机','10.203.85.13'),@('Mac','10.203.85.12'))) {
        $v=$routes|Where-Object {($_.cidr -split '/')[0] -eq $p[1]}|Select-Object -First 1
        if($v -and $v.cost -eq 'p2p') {
            Write-Host "  $($p[0]) 已直连，$($v.tunnel_proto)  RTT $($v.lat_ms) ms  丢包 $($v.loss_rate)" -ForegroundColor Green
        } elseif($v) {
            Write-Host "  $($p[0]) 在线但还未打通 P2P，可改用自建 ID" -ForegroundColor Yellow
        } else {
            Write-Host "  $($p[0]) 未加入或当前离线"
        }
    }
} catch {
    Write-Host '  本机 EasyTier 管理接口不可用' -ForegroundColor Yellow
    $flag=1
}
if($LocalOnly){exit $flag}
Write-Host ''
Write-Host '自建服务器  /  应急中继' -ForegroundColor Cyan
try {
    $endpoint=Get-Content -LiteralPath (Join-Path $folder 'server.local.json') -Raw -Encoding UTF8|ConvertFrom-Json
    $hostAddress=[string]$endpoint.host
    $sshUser=[string]$endpoint.ssh_user
    $identityFile=[string]$endpoint.ssh_identity_file
    $parsed=[Net.IPAddress]::Parse($hostAddress)
    if($parsed.AddressFamily -ne [Net.Sockets.AddressFamily]::InterNetwork -or $parsed.ToString() -cne $hostAddress -or
       $sshUser -cnotmatch '^[a-zA-Z_][a-zA-Z0-9_-]{0,31}\z' -or $identityFile -cnotmatch '^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}\z'){
        throw 'Invalid private host settings'
    }
    $cfg=Get-Content -LiteralPath (Join-Path $folder 'RustDesk.json') -Raw -Encoding UTF8|ConvertFrom-Json
    if ($cfg.host -ne $hostAddress -or $cfg.relay -ne $hostAddress) {throw 'host mismatch'}
    $ssh=Join-Path $env:SystemRoot 'System32\OpenSSH\ssh.exe'
    $key=Join-Path (Join-Path $HOME '.ssh') $identityFile
    $options=@('-i',$key,'-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=yes','-o','UpdateHostKeys=no','-o','BatchMode=yes','-o','ConnectTimeout=8','-o','ServerAliveInterval=5','-o','ServerAliveCountMax=2')
    $query='sudo -n /usr/bin/python3 -IB /srv/personal-remote/quota.py status && systemctl is-active pr-et.service pr-id.service pr-quota.service pr-hbbr.service'
    $r=@(& $ssh @options "$sshUser@$hostAddress" $query)
    $i=0
    while($i -lt $r.Count -and $r[$i] -notmatch '^\{"ledger"'){$i++}
    if($r.Count-$i -lt 5){throw 'status unavailable'}
    $state=$r[$i]|ConvertFrom-Json
    $used=[int64]$state.live_bytes
    $cap=[int64]$state.ledger.stop_bytes
    $warn=[int64]$state.ledger.warning_bytes
    if($cap -lt 1){throw 'no valid limit'}
    if($state.reset -notmatch '^day (0[1-9]|1[0-9]|2[0-8]) ([0-2]\d:[0-5]\d:[0-5]\d) \+08:00$'){
        throw 'Unknown reset schedule'
    }
    $next=[DateTime]::ParseExact(($state.ledger.month+'-'+$Matches[1]+' '+$Matches[2]),'yyyy-MM-dd HH:mm:ss',[Globalization.CultureInfo]::InvariantCulture).AddMonths(1)
    Write-Host ('  本期出站 {0:N4} GB，告警 {1:0} GB，停用 {2:0} GB，剩余 {3:N4} GB' -f ($used/1e9),($warn/1e9),($cap/1e9),([Math]::Max([int64]0,($cap-$used))/1e9))
    Write-Host ('  下次重置 '+$next.ToString('yyyy-MM-dd HH:mm:ss')+'（北京时间）')
    Write-Host "  发现 $($r[$i+1])   ID $($r[$i+2])   计量 $($r[$i+3])   中继 $($r[$i+4])"
    if($r[$i+1] -ne 'active' -or $r[$i+2] -ne 'active' -or $r[$i+3] -ne 'active'){
        Write-Host '  发现、ID 或计量服务异常，请按运维手册检查。' -ForegroundColor Yellow
        $flag=1
    }
    if($used -ge $cap){
        Write-Host '  额度用完，直连仍可用。请等待新周期。' -ForegroundColor Yellow
    } elseif(-not $state.permit -or $r[$i+4] -ne 'active'){
        Write-Host '  应急中继当前不可用。请检查服务状态和计量日志。' -ForegroundColor Yellow
        $flag=1
    } elseif($used -ge $warn){
        Write-Host '  已达预警线，大文件请使用虚拟 IP 直连。' -ForegroundColor Yellow
    } else {
        Write-Host '  中继可用，优先用 10.203.85.11:21118。' -ForegroundColor Green
    }
    Write-Host '  此处仅统计应急中继出站，整机用量请看云服务商控制台。'
} catch {
    Write-Host '  远端状态读取失败。请检查配对资料中的 server.local.json、本机网络、SSH 密钥及服务状态。' -ForegroundColor Yellow
    $flag=1
}
exit $flag

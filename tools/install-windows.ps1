#Requires -Version 5.1
#Requires -RunAsAdministrator
# Install only the signed/pinned upstream packages requested for this computer.
# Run with Windows PowerShell 5.1. The setup log contains steps and counts only.
[CmdletBinding()]
param()
$ErrorActionPreference='Stop'
Set-StrictMode -Version 2
$root=Split-Path -Parent $PSScriptRoot
$pair=Join-Path $root '配对资料'
$staging=Join-Path $root 'artifacts'
$bin=Join-Path $env:ProgramFiles 'PersonalRemote'
$private=Join-Path $bin 'private'
$rd=Join-Path $env:ProgramFiles 'RustDesk\rustdesk.exe'
$svc='PersonalRemoteET'
$log=Join-Path $pair 'setup-status.log'
$pwfile=Join-Path $pair 'Windows无人值守密码.txt'
$info=Join-Path $pair 'Windows连接信息.txt'
$et=Join-Path $bin 'easytier-core.exe'
$cli=Join-Path $bin 'easytier-cli.exe'
$etcfg=Join-Path $private 'Windows.toml'
$bootstrap='PR-Bootstrap-RustDesk'
$deny='PR-Guard-RustDesk'
$step='preflight'
$utf8=[Text.UTF8Encoding]::new($true)
$ip='10.203.85.11'
$installing=$false
$ownsEt=$false
$canLog=$false
$resumeRules=$false
function Write-ProgressLog([string]$Message) {
    [IO.File]::AppendAllText($log,([DateTime]::Now.ToString('s')+' '+$Message+[Environment]::NewLine),$utf8)
}
function Assert-Pr([bool]$OK,[string]$Message){
    if(-not $OK){throw [InvalidOperationException]::new("PR: $Message")}
}
function Confirm-Hash([string]$file,[string]$hash) {
    Assert-Pr ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -eq $hash) 'release checksum failed'
}
function Test-PlainPath([string]$file) {
    if(Test-Path -LiteralPath $file) {
        Assert-Pr (-not ((Get-Item -LiteralPath $file -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) 'unexpected link'
    }
}
function Wait-ForState([scriptblock]$Test,[int]$Seconds=30) {
    $deadline=(Get-Date).AddSeconds($Seconds)
    do {
        if (& $Test) { return $true }
        Start-Sleep -Milliseconds 800
    } while ((Get-Date) -lt $deadline)
    return $false
}
function Invoke-RdCommand([string[]]$Parts) {
    # Arguments are validated before use and never echoed or placed in a shell.
    foreach($part in $Parts) {
        Assert-Pr ($part -cmatch '^[A-Za-z0-9._+/:=-]+$') 'invalid RustDesk setting'
    }
    $pi=[Diagnostics.ProcessStartInfo]::new()
    $pi.FileName=$rd
    $pi.WorkingDirectory=Split-Path -Parent $rd
    $pi.Arguments=$Parts -join ' '
    $pi.CreateNoWindow=$true
    $pi.UseShellExecute=$false
    $pi.RedirectStandardOutput=$true
    $pi.RedirectStandardError=$true
    $proc=[Diagnostics.Process]::Start($pi)
    try {
        $out=$proc.StandardOutput.ReadToEndAsync()
        $err=$proc.StandardError.ReadToEndAsync()
        Assert-Pr ($proc.WaitForExit(18000)) 'RustDesk command timeout'
        Assert-Pr ($proc.ExitCode -eq 0) 'RustDesk command failed'
        Assert-Pr ($out.Wait(2000)) 'RustDesk output timeout'
        return $out.Result.Trim()
    } finally { $proc.Dispose() }
}
function Read-RdId {
    $v=Invoke-RdCommand -Parts @('--get-id')
    return (($v -split '\r?\n' | Where-Object {$_ -match '^[0-9]{5,16}$'} | Select-Object -Last 1) -as [string])
}
function Test-RdSetting([string]$key, [string]$value) {
    $v=Invoke-RdCommand -Parts @('--option',$key)
    return ($v -split '\r?\n' -ccontains $value)
}
function Set-RdSetting([string]$key, [string]$value){
    for($i=0;$i -lt 3;$i++) {
        $null=Invoke-RdCommand -Parts @('--option',$key,$value)
        if(Test-RdSetting $key $value){return}
        Start-Sleep -Milliseconds 700
    }
    throw [InvalidOperationException]::new("PR: setting not confirmed $key")
}
function Test-EtRunning {
    $s=Get-Service -Name $svc -ErrorAction SilentlyContinue
    if(-not $s -or $s.Status -ne 'Running'){return $false}
    $addr=Get-NetIPAddress -AddressFamily IPv4 -IPAddress $ip -ErrorAction SilentlyContinue
    return [bool]($addr -and $addr.AddressState -eq 'Preferred')
}
function Assert-ServicePath([string]$name,[string]$program) {
    $s=Get-CimInstance Win32_Service -Filter "Name='$name'"
    Assert-Pr ($s -and $s.PathName.Replace('\\?\','') -match ('^"'+[regex]::Escape($program)+'"(\s|$)')) 'unrecognized service executable'
}
function Add-PrRule([string]$Name,[hashtable]$options) {
    $k='PR-'+$Name
    if($resumeRules -and $Name -in @('Overlay-NoOtherTCP','Overlay-NoUDP')) {
        $existing=Get-NetFirewallRule -Name $k -ErrorAction SilentlyContinue
        if($existing){
            $filter=$existing|Get-NetFirewallAddressFilter
            Assert-Pr ($existing.Group -eq 'Personal Remote' -and $existing.Direction -eq 'Inbound' -and $existing.Action -eq 'Block' -and $existing.Enabled -eq 'True' -and $filter.LocalAddress -contains $ip) 'existing scope does not match'
            return
        }
    }
    $null=New-NetFirewallRule -Name $k -DisplayName ('Personal Remote - '+$Name) -Group 'Personal Remote' -Enabled True -Profile Any @options
}
function Confirm-RdListening {
    $c=Get-NetTCPConnection -State Listen -LocalPort 21118 -ErrorAction SilentlyContinue | Select-Object -First 1
    return [bool]($c -and ((Get-Process -Id $c.OwningProcess -ErrorAction SilentlyContinue).Path -eq $rd))
}
try {
    Assert-Pr ([Environment]::Is64BitProcess) '64-bit Windows PowerShell required'
    foreach($p in @($root,$pair,$staging,$info,$pwfile,$log,(Join-Path $pair 'Windows.toml'),(Join-Path $pair 'RustDesk.json'),(Join-Path $pair 'server.local.json'))){ Test-PlainPath $p }
    $acl=Get-Acl -LiteralPath $pair
    $self=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $allowed=@($self,'S-1-5-18','S-1-5-32-544')
    $other=@($acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])|Where-Object {$_.IdentityReference.Value -notin $allowed})
    Assert-Pr ($acl.AreAccessRulesProtected -and $other.Count -eq 0) 'pairing directory must be private'
    $canLog=$true
    Write-ProgressLog 'BEGIN preflight'
    if(Test-Path -LiteralPath $bin){
        Test-PlainPath $bin
        Test-PlainPath $private
        $resumeRules=([IO.File]::ReadAllText($log).Contains('PASS packages, protected paths, self-host settings') -and (Test-Path -LiteralPath $etcfg))
        Assert-Pr $resumeRules 'installation directory already exists'
    }
    Assert-Pr (-not (Test-Path -LiteralPath (Split-Path -Parent $rd))) 'RustDesk installation already exists'
    Assert-Pr (-not (Test-Path -LiteralPath $pwfile)) 'existing device password detected'
    Assert-Pr (-not (Get-Service -Name RustDesk,$svc -ErrorAction SilentlyContinue)) 'service already exists'
    Assert-Pr (-not (Get-Process -Name rustdesk,easytier-core -ErrorAction SilentlyContinue)) 'a remote client is already running'
    Assert-Pr (-not (Get-NetFirewallRule -Name 'PR-*' -ErrorAction SilentlyContinue | Where-Object {$_.Group -eq 'Personal Remote' -and $_.Name -notin @('PR-Overlay-NoOtherTCP','PR-Overlay-NoUDP')})) 'previous firewall settings detected'
    Assert-Pr (-not (Get-NetFirewallProfile | Where-Object {$_.Enabled -ne 'True'})) 'firewall not active'
    Assert-Pr (-not (Get-NetTCPConnection -State Listen | Where-Object {$_.LocalPort -in 11010,15888,21118})) 'TCP port conflict'
    Assert-Pr (-not (Get-NetUDPEndpoint | Where-Object {$_.LocalPort -eq 11010})) 'UDP port conflict'
    Assert-Pr (-not (Get-NetIPAddress -AddressFamily IPv4|Where-Object {$_.IPAddress -like '10.203.85.*'})) 'existing subnet conflict'
    $endpoint=Get-Content -LiteralPath (Join-Path $pair 'server.local.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    $serverIPv4=[string]$endpoint.host
    $parsed=[Net.IPAddress]::Parse($serverIPv4)
    Assert-Pr ($parsed.AddressFamily -eq [Net.Sockets.AddressFamily]::InterNetwork -and $parsed.ToString() -ceq $serverIPv4) 'expected a pinned IPv4 address'
    $cfg=Get-Content -LiteralPath (Join-Path $pair 'RustDesk.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    Assert-Pr ($cfg.host -is [string] -and $cfg.host -ceq $serverIPv4 -and $cfg.relay -eq $cfg.host -and $cfg.api -eq '' -and $cfg.key -cmatch '^[A-Za-z0-9+/]{43}=$') 'self-host configuration mismatch'
    $src=Join-Path $staging 'rustdesk-1.5.5-x86_64.exe'
    $rdhash='24102101febd3cecd44a31b015c36221bb21bd5369a580435252b43353888cd9'
    Confirm-Hash $src $rdhash
    $etdir=Join-Path $staging 'et-cli\easytier-windows-x86_64'
    $files=@{
        'easytier-cli.exe'='2FE5D84768FA6E9942715310306F6759FC108A8F7715A446AC9E75EB6D3AC611'
        'easytier-core.exe'='E0B4C1FDB1041E179235451AD6433D691E4B2978E87E8C762DB48CB7BAA747A9'
        'wintun.dll'='E5DA8447DC2C320EDC0FC52FA01885C103DE8C118481F683643CACC3220DAFCE'
        'Packet.dll'='C7C03A87EAC7243CCBE331554624B18803010B740E311FC8CFDDB573096EACAC'
        'WinDivert64.sys'='8DA085332782708D8767BCACE5327A6EC7283C17CFB85E40B03CD2323A90DDC2'
    }
    $step='protected copy'
    if(-not $resumeRules){
        $null=New-Item -Path $bin -ItemType Directory
        $null=New-Item -Path $private -ItemType Directory
    }
    & "$env:SystemRoot\System32\icacls.exe" $private '/inheritance:r' '/grant:r' '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
    Assert-Pr ($LASTEXITCODE -eq 0) 'service directory ACL'
    foreach($f in $files.Keys){
        $target=Join-Path $bin $f
        if(-not $resumeRules){[IO.File]::Copy((Join-Path $etdir $f),$target,$false)}
        Confirm-Hash $target $files[$f]
    }
    $setup=Join-Path $private 'rustdesk-1.5.5-x86_64.exe'
    if(-not $resumeRules){[IO.File]::Copy($src,$setup,$false)}
    Confirm-Hash $setup $rdhash
    $sig=Get-AuthenticodeSignature -LiteralPath $setup
    Assert-Pr ($sig.Status -eq 'Valid' -and $sig.SignerCertificate.Subject -like 'CN=Purslane,*') 'invalid vendor signature'
    if(-not $resumeRules){[IO.File]::Copy((Join-Path $pair 'Windows.toml'),$etcfg,$false)}
    Confirm-Hash $etcfg (Get-FileHash -LiteralPath (Join-Path $pair 'Windows.toml')).Hash
    $toml=[IO.File]::ReadAllText($etcfg)
    foreach($required in @('ipv4 = "10.203.85.11/24"','p2p_only = true','disable_relay_data = true','private_mode = true','enable_encryption = true','disable_upnp = true','enable_exit_node = false','peer_public_key =',"udp://${serverIPv4}:11010","tcp://${serverIPv4}:11010")){
        Assert-Pr ($toml.Contains($required)) 'unexpected network configuration'
    }
    Assert-Pr ($toml -notmatch '(?i)proxy_network|port_forward|exit_nodes|route[s]?\s*=|(?:https?|wss?)://') 'unexpected routing directive'
    Write-ProgressLog 'PASS packages, protected paths, self-host settings'
    $step='firewall'
    Add-PrRule 'Overlay-NoOtherTCP' @{Direction='Inbound';Action='Block';Protocol='TCP';LocalAddress=$ip;LocalPort=@('1-21117','21119-65535')}
    Add-PrRule 'Overlay-NoUDP' @{Direction='Inbound';Action='Block';Protocol='UDP';LocalAddress=$ip}
    $step='RustDesk IPv4 scope'
    Add-PrRule 'Guard-RustDesk' @{Direction='Inbound';Action='Block';Program=$rd;Protocol='TCP';LocalPort='21118';RemoteAddress=@('1.0.0.0-10.203.85.11','10.203.85.14-223.255.255.255')}
    $step='RustDesk IPv6 scope'
    Add-PrRule 'Guard-RustDesk-v6' @{Direction='Inbound';Action='Block';Program=$rd;Protocol='TCP';LocalPort='21118';RemoteAddress=@('2000::/3','fc00::/7','fe80::/10')}
    $step='P2P firewall'
    Add-PrRule 'RustDesk-Overlay' @{Direction='Inbound';Action='Allow';Program=$rd;Protocol='TCP';LocalAddress=$ip;LocalPort='21118';RemoteAddress=@('10.203.85.12','10.203.85.13')}
    foreach($proto in @('TCP','UDP')) {
        Add-PrRule "EasyTier-$proto" @{Direction='Inbound';Action='Allow';Program=$et;Protocol=$proto;LocalPort=11010}
    }
    Write-ProgressLog 'PASS scoped rules, direct desktop limited to two virtual peers'
    $step='EasyTier installation'
    $null=& $cli service -n $svc install --display-name 'Personal Remote EasyTier' --core-path $et --service-work-dir $private --core-args -c $etcfg -r 127.0.0.1:15888 --rpc-portal-whitelist 127.0.0.1/32
    Assert-Pr ($LASTEXITCODE -eq 0) 'EasyTier registration failed'
    Assert-ServicePath $svc $et
    $ownsEt=$true
    Set-Service -Name $svc -StartupType Automatic
    if((Get-Service -Name $svc).Status -ne 'Running'){Start-Service -Name $svc}
    $step='EasyTier adapter'
    Assert-Pr (Wait-ForState { Test-EtRunning } 45) 'virtual adapter not ready'
    $rpc=@(Get-NetTCPConnection -State Listen -LocalPort 15888 -ErrorAction SilentlyContinue)
    Assert-Pr ($rpc.Count -eq 1 -and $rpc[0].LocalAddress -eq '127.0.0.1') 'unexpected management address'
    Write-ProgressLog 'PASS EasyTier automatic service, private adapter, loopback management'
    $step='RustDesk installation'
    Add-PrRule 'Bootstrap-RustDesk' @{Direction='Outbound';Action='Block';Program=$rd}
    $installing=$true
    $installer=Start-Process -FilePath $setup -WindowStyle Hidden -ArgumentList @('--silent-install','printer=0','FIREWALLRULES=0') -WorkingDirectory $private -PassThru
    Assert-Pr ($installer.WaitForExit(120000)) 'vendor installer still running'
    Assert-Pr (Wait-ForState { (Test-Path -LiteralPath $rd) -and (Get-Service -Name RustDesk -ErrorAction SilentlyContinue) } 40) 'vendor service unavailable'
    Assert-ServicePath 'RustDesk' $rd
    Set-Service -Name RustDesk -StartupType Automatic
    if((Get-Service RustDesk).Status -ne 'Running'){ Start-Service RustDesk }
    $broad=Get-NetFirewallRule -DisplayName 'RustDesk Service' -ErrorAction SilentlyContinue | Where-Object {$_.Direction -eq 'Inbound' -and $_.Action -eq 'Allow' -and $_.Enabled -eq 'True'}
    foreach($rule in $broad) {
        if(($rule | Get-NetFirewallApplicationFilter).Program -eq $rd) { $rule | Disable-NetFirewallRule | Out-Null }
    }
    Write-ProgressLog 'PASS RustDesk automatic service, vendor firewall check'
    $step='RustDesk IPC'
    Assert-Pr (Wait-ForState { [bool](Read-RdId) } 35) 'host IPC unavailable'
    $step='RustDesk self-host'
    $settings=[ordered]@{
        'key'=$cfg.key
        'custom-rendezvous-server'=$cfg.host
        'relay-server'=$cfg.relay
        'enable-lan-discovery'='N'
        'enable-tunnel'='N'
        'enable-terminal'='N'
        'enable-camera'='N'
        'enable-remote-printer'='N'
        'enable-audio'='N'
        'allow-remote-config-modification'='N'
        'allow-remote-cm-modification'='N'
        'enable-keyboard'='Y'
        'enable-file-transfer'='Y'
        'direct-access-port'='21118'
    }
    foreach($key in $settings.Keys) { Set-RdSetting $key $settings[$key] }
    Write-ProgressLog 'PASS server key, ID host, relay host, keyboard, file transfer, auxiliary restrictions'
    $step='RustDesk password'
    $rng=[Security.Cryptography.RandomNumberGenerator]::Create()
    $bytes=New-Object byte[] 21
    try {
        do {
            $rng.GetBytes($bytes)
            $password=[Convert]::ToBase64String($bytes).Replace('+','-').Replace('/','_')
        } while ($password[0] -eq '-' -or $password -cnotmatch '[A-Z]' -or
                 $password -cnotmatch '[a-z]' -or $password -notmatch '[0-9]')
    } finally {
        [Array]::Clear($bytes,0,$bytes.Length)
        $rng.Dispose()
    }
    [IO.File]::WriteAllText($pwfile,$password,$utf8)
    $ack=Invoke-RdCommand -Parts @('--password',$password)
    $password=$null
    Assert-Pr ($ack -match '(?m)^Done!\s*$') 'password not acknowledged'
    Set-RdSetting 'verification-method' 'use-permanent-password'
    Set-RdSetting 'approve-mode' 'password'
    Set-RdSetting 'direct-server' 'Y'
    Write-ProgressLog 'PASS permanent-password acknowledgment and password-only mode'
    $step='RustDesk persistence'
    Start-Sleep -Seconds 3
    Restart-Service -Name RustDesk
    Assert-Pr (Wait-ForState { Confirm-RdListening } 50) 'direct port not ready after service restart'
    foreach($k in @('custom-rendezvous-server','key','relay-server','enable-file-transfer','enable-tunnel','enable-terminal','enable-lan-discovery')){
        Assert-Pr (Test-RdSetting $k $settings[$k]) "not persisted $k"
    }
    Assert-Pr ((Test-RdSetting 'verification-method' 'use-permanent-password') -and (Test-RdSetting 'approve-mode' 'password') -and (Test-RdSetting 'direct-server' 'Y')) 'authentication settings did not persist'
    Assert-Pr ((Get-NetFirewallRule -Name $deny).Enabled -eq 'True') 'direct guard disabled'
    $step='connect to private RustDesk'
    Remove-NetFirewallRule -Name $bootstrap
    $installing=$false
    Start-Sleep -Seconds 6
    $realId=Read-RdId
    Assert-Pr ([bool]$realId) 'missing device ID'
    $lines=@('Windows 远控连接信息','日常使用  EasyTier 在线后，在 RustDesk 输入 10.203.85.11:21118',('备用连接  导入自建 RustDesk 服务器配置，输入 ID '+$realId),'两种方式的永久密码均在同目录 Windows无人值守密码.txt 中。','请不要将该目录共享、上传或整包发送给其他人。')
    [IO.File]::WriteAllLines($info,[string[]]$lines,$utf8)
    Write-ProgressLog 'PASS RustDesk restart, port, authentication, connection profile'
    Assert-Pr (Test-EtRunning) 'virtual adapter no longer available'
    $peers=(& $cli -p 127.0.0.1:15888 -o json peer |Out-String|ConvertFrom-Json)
    Assert-Pr ([bool]($peers|Where-Object {$_.hostname -eq 'bridge-discovery' -and $_.cost -eq 'p2p'})) 'discovery node not yet connected'
    Write-ProgressLog 'COMPLETE Windows configuration and discovery'
    exit 0
} catch {
    if ($canLog) {
        $why=$_.Exception.GetType().Name
        if($_.Exception.Message.StartsWith('PR: ')) {$why=$_.Exception.Message}
        Write-ProgressLog ("ERROR $step line "+$_.InvocationInfo.ScriptLineNumber+' '+$why+' code='+$_.Exception.HResult)
    }
    if ($installing) {
        # The new outbound block remains in place on incomplete RustDesk setup.
        $s=Get-CimInstance Win32_Service -Filter "Name='RustDesk'" -ErrorAction SilentlyContinue
        if($s -and $s.PathName -match ('^"'+[regex]::Escape($rd)+'"(\s|$)')) {
            Stop-Service RustDesk -ErrorAction SilentlyContinue
            Set-Service RustDesk -StartupType Manual -ErrorAction SilentlyContinue
        }
    }
    if($ownsEt -and $step -eq 'EasyTier adapter'){
        Stop-Service $svc -ErrorAction SilentlyContinue
        Set-Service $svc -StartupType Manual -ErrorAction SilentlyContinue
    }
    exit 1
}

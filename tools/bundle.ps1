#Requires -Version 5.1
param([ValidateSet('All','Android','Mac')][string]$Only='All')
$ErrorActionPreference='Stop'
$here=Split-Path -Parent $PSScriptRoot
$private=Join-Path $here '配对资料'
$packages=Join-Path $here '安装包'
$mine=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
function Test-PrAcl([string]$file) {
    $acl=Get-Acl -LiteralPath $file
    $ar=$acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])
    if($ar.Count -ne 3 -or ($ar|Where-Object {$_.IdentityReference.Value -notin @($mine,'S-1-5-32-544','S-1-5-18')})){throw 'Directory ACL mismatch'}
    if((Get-Item -Force -LiteralPath $file).Attributes -band [IO.FileAttributes]::ReparsePoint){throw 'Unexpected link'}
}
function Copy-PrFile([string]$source,[string]$folder){
    $target=Join-Path $folder ([IO.Path]::GetFileName($source))
    if(-not(Test-Path -LiteralPath $target)){[IO.File]::Copy($source,$target,$false)}
    Test-PrAcl $target
    if((Get-FileHash -LiteralPath $target).Hash -ne (Get-FileHash -LiteralPath $source).Hash){throw 'Bundle mismatch. A file already exists with different content.'}
}
Test-PrAcl $private
foreach($p in @(@('Android-ARM64','复制到手机','Android'),@('Mac-Apple-Silicon','复制到 Mac 苹果芯片','Mac'),@('Mac-Intel','复制到 Mac Intel','Mac'))){
    if($Only -ne 'All' -and $p[2] -ne $Only){continue}
    $pkg=Join-Path $packages $p[0]
    $bundle=Join-Path $private $p[1]
    if(-not(Test-Path -LiteralPath $bundle)){$null=New-Item $bundle -ItemType Directory}
    Test-PrAcl $bundle
    $files=@(Get-ChildItem -LiteralPath $pkg -File|Where-Object Extension -in '.apk','.dmg')
    if($files.Count -ne 2){throw "Incomplete $($p[0])"}
    foreach($file in $files) {Copy-PrFile $file.FullName $bundle}
    Copy-PrFile (Join-Path $private ($p[2]+'.toml')) $bundle
    Copy-PrFile (Join-Path $private 'RustDesk导入.txt') $bundle
    $contents=@(Get-ChildItem -LiteralPath $bundle -Force)
    if($contents.Count -ne 4){throw 'Unexpected extra contents'}
    "PASS $($p[1])  4 files, ACL and content verified"
}

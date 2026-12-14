<#
.SYNOPSIS
  把本地目录或文件同步到小车（增量、快速）。

.DESCRIPTION
  优先用 rsync 增量同步（只传变化的文件，无需预删除，不嵌套，单次连接）。
  若系统未装 rsync，回退到 scp（预删除 + 上传，两次连接）。
  默认不验证以省一次连接，加 -Verify 远程 ls 确认。

  注意：Windows OpenSSH 不支持 ControlMaster 连接复用，故不使用。

  前提：已用 .\connect-car.ps1 -SetupKey 配置免密登录，否则会提示输密码。

.PARAMETER Path
  要同步的本地目录或文件，默认 previous-fixes。
  支持相对路径（相对当前工作目录）和绝对路径。

.PARAMETER RemoteDir
  远程目标父目录，默认 ~/car-course。
  本地 Path 的 basename 会拼到此目录下作为最终目标。

.PARAMETER User
  小车登录用户名，默认 zoey。

.PARAMETER CarHost
  小车主机名或 IP，默认 zoey.local。

.PARAMETER NoClean
  仅 scp 模式生效：跳过预删除远程同名目标。rsync 模式忽略此参数。

.PARAMETER Verify
  传完后远程 ls 验证（默认不验证以省一次连接）。

.EXAMPLE
  .\sync-to-car.ps1
  把 previous-fixes 同步到小车 ~/car-course/previous-fixes。

.EXAMPLE
  .\sync-to-car.ps1 task13
  把 task13 同步到小车 ~/car-course/task13。

.EXAMPLE
  .\sync-to-car.ps1 previous-fixes -Verify
  同步后远程 ls 验证。

.EXAMPLE
  .\sync-to-car.ps1 extensions\manual\radar.py
  只同步单个文件，自动保留相对项目根的目录结构，
  远程落到 ~/car-course/extensions/manual/radar.py。

.EXAMPLE
  .\sync-to-car.ps1 extensions\manual
  只同步 manual 子目录，远程落到 ~/car-course/extensions/manual。
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [string]$Path = 'previous-fixes',

    [string]$RemoteDir = '~/car-course',

    [string]$User = 'zoey',

    [string]$CarHost = 'zoey.local',

    [switch]$NoClean,

    [switch]$Verify
)

$ErrorActionPreference = 'Stop'

$hasScp   = [bool](Get-Command scp  -ErrorAction SilentlyContinue)
$hasSsh   = [bool](Get-Command ssh  -ErrorAction SilentlyContinue)
$hasRsync = [bool](Get-Command rsync -ErrorAction SilentlyContinue)

if (-not $hasScp -and -not $hasRsync) {
    Write-Error '未找到 scp 或 rsync。Windows 10 及以上自带 OpenSSH 客户端，可在"设置 - 应用 - 可选功能"中安装。'
    exit 1
}
if ($hasRsync -and -not $hasSsh) {
    Write-Error 'rsync 需要 ssh，但未找到 ssh。'
    exit 1
}

$localPath = (Resolve-Path -Path $Path -ErrorAction Stop).Path
$baseName  = Split-Path -Leaf $localPath
$target    = "$User@$CarHost"
$isDir = (Get-Item $localPath) -is [System.IO.DirectoryInfo]

# 计算相对项目根的路径，单文件/子目录同步时保留远程目录结构
$scriptDir   = Split-Path -Parent $MyInvocation.MyCommand.Path
$projectRoot = Split-Path -Parent $scriptDir
$relPath = $null
if ($localPath.StartsWith($projectRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
    $relPath = $localPath.Substring($projectRoot.Length).TrimStart('\', '/')
}
if ($relPath) {
    $remoteTarget = "$RemoteDir/$($relPath -replace '\\', '/')"
} else {
    $remoteTarget = "$RemoteDir/$baseName"
}
$remoteParent = $remoteTarget
if ($remoteParent.Contains('/')) {
    $remoteParent = $remoteParent.Substring(0, $remoteParent.LastIndexOf('/'))
}

Write-Host "本地源  : $localPath" -ForegroundColor Cyan
Write-Host "远程目标: $target`:$remoteTarget" -ForegroundColor Cyan

$sshOpts = @('-o', 'StrictHostKeyChecking=accept-new')

if ($hasRsync) {
    Write-Host "模式: rsync 增量同步" -ForegroundColor Green
    $rsyncArgs = @(
        '-az', '--delete',
        '-e', "ssh $($sshOpts -join ' ')"
    )
    if ($isDir) {
        $src = "$localPath/"
    } else {
        $src = $localPath
    }
    Write-Host "同步中 ..." -ForegroundColor Cyan
    & rsync @rsyncArgs $src "${target}:$remoteTarget"
    if ($LASTEXITCODE -ne 0) {
        Write-Error "rsync 失败，退出码 $LASTEXITCODE。"
        exit $LASTEXITCODE
    }
} else {
    Write-Host "模式: scp（未检测到 rsync，建议安装以加速）" -ForegroundColor Yellow
    $scpArgs = @('-o', 'StrictHostKeyChecking=accept-new')
    if ($isDir) { $scpArgs = @('-r') + $scpArgs }

    if ($isDir -and -not $NoClean) {
        Write-Host "预删除远程 $remoteTarget ..." -ForegroundColor Yellow
        & ssh @sshOpts $target "rm -rf `"$remoteTarget`""
        if ($LASTEXITCODE -ne 0) {
            Write-Error "远程预删除失败，退出码 $LASTEXITCODE。可加 -NoClean 跳过。"
            exit $LASTEXITCODE
        }
    }

    # 确保远程父目录存在，保留子目录结构
    if ($remoteParent -and $remoteParent -ne $RemoteDir) {
        & ssh @sshOpts $target "mkdir -p `"$remoteParent`""
    }

    Write-Host "上传中 ..." -ForegroundColor Cyan
    if ($isDir) {
        & scp @scpArgs $localPath "${target}:$remoteParent"
    } else {
        & scp @scpArgs $localPath "${target}:$remoteTarget"
    }
    if ($LASTEXITCODE -ne 0) {
        Write-Error "scp 失败，退出码 $LASTEXITCODE。"
        exit $LASTEXITCODE
    }
}

if ($Verify) {
    Write-Host "验证远程目录 ..." -ForegroundColor Cyan
    & ssh @sshOpts $target "ls -la `"$remoteTarget`" 2>/dev/null | head -n 20"
}

Write-Host "完成：$baseName -> $target`:$remoteTarget" -ForegroundColor Green
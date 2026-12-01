# Shared by the Windows installer and repair launcher. Windows PowerShell 5.1.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

function Get-VoiceLabManifest {
    param([string]$Root)
    $ManifestPath = Join-Path $Root 'scripts\windows-bootstrap-manifest.json'
    if (-not (Test-Path -LiteralPath $ManifestPath -PathType Leaf)) { throw '安装文件缺少依赖清单，请重新下载完整安装包。' }
    return Get-Content -LiteralPath $ManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
}

function Test-VoiceLabHash {
    param([string]$Path, [string]$Expected)
    return (Test-Path -LiteralPath $Path -PathType Leaf) -and ((Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash -ieq $Expected)
}

function Receive-VoiceLabDownload {
    param([string]$Url, [string]$Destination)
    $Offset = if (Test-Path -LiteralPath $Destination) { (Get-Item -LiteralPath $Destination).Length } else { 0 }
    $Request = [Net.HttpWebRequest]::Create($Url)
    $Request.UserAgent = 'VoiceLab-Windows-Installer'
    $Request.Accept = 'application/octet-stream'
    $Request.Timeout = 30000
    # Timeout on inactivity, not total download duration. A slow but active
    # connection may finish without losing an already downloaded prefix.
    $Request.ReadWriteTimeout = 120000
    if ($Offset -gt 0) { $Request.AddRange($Offset) }
    $Response = $null
    $DownloadStream = $null
    $FileStream = $null
    try {
        $Response = $Request.GetResponse()
        $Mode = if ($Offset -gt 0 -and [int]$Response.StatusCode -eq 206) { [IO.FileMode]::Append } else { [IO.FileMode]::Create }
        $DownloadStream = $Response.GetResponseStream()
        $FileStream = [IO.File]::Open($Destination, $Mode, [IO.FileAccess]::Write, [IO.FileShare]::Read)
        $Buffer = New-Object byte[] 65536
        $Received = [long]0
        while (($Read = $DownloadStream.Read($Buffer, 0, $Buffer.Length)) -gt 0) {
            $FileStream.Write($Buffer, 0, $Read)
            $Received += $Read
        }
        if ($Response.ContentLength -ge 0 -and $Received -ne $Response.ContentLength) { throw '下载中断，已保留进度供下次继续。' }
    } catch [Net.WebException] {
        if ($_.Exception.Response -and [int]$_.Exception.Response.StatusCode -eq 416) {
            Remove-Item -LiteralPath $Destination -Force -ErrorAction SilentlyContinue
        }
        throw
    } finally {
        if ($FileStream) { $FileStream.Dispose() }
        if ($DownloadStream) { $DownloadStream.Dispose() }
        if ($Response) { $Response.Dispose() }
    }
}

function Get-VoiceLabAsset {
    param([string]$Root, [string]$Key)
    $Manifest = Get-VoiceLabManifest $Root
    $Asset = $Manifest.assets.$Key
    if (-not $Asset -or -not $Asset.file -or $Asset.sha256 -notmatch '^[a-fA-F0-9]{64}$') { throw "依赖清单无效：$Key" }
    if ([IO.Path]::GetFileName([string]$Asset.file) -ne [string]$Asset.file) { throw '依赖文件名不安全。' }
    $Cache = Join-Path $Root '.runtime\installer-cache'
    New-Item -ItemType Directory -Path $Cache -Force | Out-Null
    $Target = Join-Path $Cache $Asset.file
    if (Test-VoiceLabHash $Target $Asset.sha256) { return $Target }
    $Bundled = Join-Path (Join-Path $Root 'bootstrap') $Asset.file
    if (Test-Path -LiteralPath $Bundled) {
        if (-not (Test-VoiceLabHash $Bundled $Asset.sha256)) { throw "安装包内的 $($Asset.file) 校验失败，请重新下载安装包。" }
        Copy-Item -LiteralPath $Bundled -Destination $Target -Force
        return $Target
    }
    $Urls = @($Asset.url) + @($Asset.fallback_urls)
    $LastFailure = ''
    foreach ($Url in $Urls) {
        if (-not $Url -or -not ([string]$Url).StartsWith('https://')) { continue }
        for ($Attempt = 1; $Attempt -le 3; $Attempt++) {
            $Partial = "$Target.download"
            try {
                Write-Host "下载 $($Asset.file)（第 $Attempt 次）..."
                Receive-VoiceLabDownload -Url $Url -Destination $Partial
                if (-not (Test-VoiceLabHash $Partial $Asset.sha256)) {
                    Remove-Item -LiteralPath $Partial -Force -ErrorAction SilentlyContinue
                    throw '下载文件的 SHA256 校验不符。'
                }
                Move-Item -LiteralPath $Partial -Destination $Target -Force
                return $Target
            } catch {
                $LastFailure = $_.Exception.Message
                if ($Attempt -lt 3) { Start-Sleep -Seconds $Attempt }
            }
        }
    }
    throw "无法下载 $($Asset.file)：$LastFailure。联网后重新运行安装器或修复脚本即可继续。"
}

function Expand-VoiceLabZip {
    param([string]$Archive, [string]$Destination)
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    New-Item -ItemType Directory -Path $Destination -Force | Out-Null
    $Base = [IO.Path]::GetFullPath($Destination).TrimEnd('\') + '\'
    $Zip = [IO.Compression.ZipFile]::OpenRead($Archive)
    try {
        foreach ($Entry in $Zip.Entries) {
            $Resolved = [IO.Path]::GetFullPath((Join-Path $Destination $Entry.FullName))
            if (-not $Resolved.StartsWith($Base, [StringComparison]::OrdinalIgnoreCase)) { throw '依赖压缩包中存在越界路径。' }
        }
    } finally { $Zip.Dispose() }
    Expand-Archive -LiteralPath $Archive -DestinationPath $Destination -Force
}

function Test-VoiceLabVCRuntime {
    foreach ($Key in @('HKLM:\SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\x64', 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\VisualStudio\14.0\VC\Runtimes\x64')) {
        $Installed = Get-ItemProperty -LiteralPath $Key -ErrorAction SilentlyContinue
        if ($Installed -and $Installed.Installed -eq 1 -and $Installed.Major -ge 14 -and $Installed.Minor -ge 29) { return $true }
    }
    return $false
}

function Test-VoiceLabCable {
    # Require the capture AND render endpoints, not an unrelated loopback
    # plug-in or only an uninstall receipt left by a failed installation.
    $Names = @()
    if (Get-Command Get-PnpDevice -ErrorAction SilentlyContinue) {
        try { $Names = @(Get-PnpDevice -Class AudioEndpoint -PresentOnly -ErrorAction Stop | Where-Object { $_.Status -eq 'OK' } | ForEach-Object { $_.FriendlyName }) } catch { $Names = @() }
    }
    $HasInput = @($Names | Where-Object { $_ -match '(?i)\bCABLE Input\b' }).Count -gt 0
    $HasOutput = @($Names | Where-Object { $_ -match '(?i)\bCABLE Output\b' }).Count -gt 0
    if ($HasInput -and $HasOutput) { return $true }
    $EndpointText = @{}
    foreach ($Direction in @('Capture', 'Render')) {
        $Values = @()
        $RegistryRoot = "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\$Direction"
        foreach ($Endpoint in @(Get-ChildItem -LiteralPath $RegistryRoot -ErrorAction SilentlyContinue)) {
            $State = Get-ItemProperty -LiteralPath $Endpoint.PSPath -ErrorAction SilentlyContinue
            if (-not $State -or ($State.DeviceState -band 1) -eq 0) { continue }
            $Properties = Get-ItemProperty -LiteralPath (Join-Path $Endpoint.PSPath 'Properties') -ErrorAction SilentlyContinue
            if ($Properties) { $Values += @($Properties.PSObject.Properties | Where-Object { $_.Name -notlike 'PS*' } | ForEach-Object { [string]$_.Value }) }
        }
        $EndpointText[$Direction] = $Values -join ' '
    }
    return ($EndpointText.Capture -match '(?i)\bCABLE Output\b') -and ($EndpointText.Render -match '(?i)\bCABLE Input\b')
}

function Assert-VoiceLabPublisher {
    param([string]$Path, [string]$PublisherPattern)
    $Signature = Get-AuthenticodeSignature -LiteralPath $Path
    if ($Signature.Status -ne 'Valid' -or -not $Signature.SignerCertificate -or $Signature.SignerCertificate.Subject -notmatch $PublisherPattern) {
        throw "安装程序签名不受信任：$([IO.Path]::GetFileName($Path))。未执行该文件。"
    }
}

function Write-VoiceLabPrerequisiteState {
    param([string]$Root, [hashtable]$State)
    $Path = Join-Path $Root '.runtime\prerequisites.json'
    [IO.File]::WriteAllText($Path, ($State | ConvertTo-Json -Depth 5), (New-Object Text.UTF8Encoding($false)))
}

function Install-VoiceLabPrerequisites {
    param([string]$Root, [switch]$SkipDriver, [switch]$Repair)
    $State = @{ vc_runtime = (Test-VoiceLabVCRuntime); virtual_cable = (Test-VoiceLabCable); reboot_required = $false; driver_pending = $false }
    if (-not $State.vc_runtime) {
        Write-Host '准备微软 VC++ x64 运行库；Windows 将请求管理员确认。'
        $Installer = Get-VoiceLabAsset $Root 'vc_redist_x64'
        Assert-VoiceLabPublisher $Installer '(?i)Microsoft Corporation'
        try { $Process = Start-Process -FilePath $Installer -ArgumentList @('/install', '/passive', '/norestart') -Verb RunAs -Wait -PassThru } catch { throw 'VC++ 运行库安装未完成。需要允许 Windows 管理员确认，然后重新运行安装器。' }
        if ($Process.ExitCode -notin @(0, 1638, 1641, 3010)) { throw "VC++ 运行库安装失败，退出码 $($Process.ExitCode)。" }
        $State.reboot_required = $Process.ExitCode -in @(1641, 3010)
        $State.vc_runtime = Test-VoiceLabVCRuntime
        if (-not $State.vc_runtime) { throw 'VC++ 运行库尚未就绪，请完成安装或重启 Windows 后重试。' }
    } else { Write-Host '微软 VC++ x64 运行库已就绪。' }

    $Pending = Join-Path $Root '.runtime\virtual-microphone-pending.json'
    if ($State.virtual_cable) {
        Write-Host 'VB-CABLE 输入和输出设备已就绪。'
        Remove-Item -LiteralPath $Pending -Force -ErrorAction SilentlyContinue
    } elseif ($SkipDriver -or ((Test-Path -LiteralPath $Pending) -and -not $Repair)) {
        $State.driver_pending = $true
        Write-Host '虚拟麦克风待安装或重启；本次先准备程序，耳机试听仍可使用。'
    } else {
        try {
            Write-Host '未检测到 VB-CABLE，正在准备官方驱动。请在弹出的官方界面中点 Install Driver，并允许管理员确认。'
            $Archive = Get-VoiceLabAsset $Root 'vbcable'
            $DriverDirectory = Join-Path $Root '.runtime\windows-bootstrap\vbcable'
            Expand-VoiceLabZip $Archive $DriverDirectory
            $Candidates = @(Get-ChildItem -LiteralPath $DriverDirectory -Filter '*Setup*x64*.exe' -Recurse)
            if ($Candidates.Count -eq 0) { $Candidates = @(Get-ChildItem -LiteralPath $DriverDirectory -Filter '*Setup*.exe' -Recurse | Where-Object { $_.Name -notmatch '(?i)arm|x86' }) }
            if ($Candidates.Count -eq 0) { throw '官方驱动包内缺少 x64 安装程序。' }
            $Driver = $Candidates[0].FullName
            Assert-VoiceLabPublisher $Driver '(?i)Vincent Burel|VB-Audio'
            $Process = Start-Process -FilePath $Driver -WorkingDirectory $DriverDirectory -Verb RunAs -Wait -PassThru
            if ($Process.ExitCode -notin @(0, 1641, 3010)) { throw "驱动安装程序返回 $($Process.ExitCode)。" }
            $State.virtual_cable = Test-VoiceLabCable
            $State.driver_pending = -not $State.virtual_cable
            if ($Process.ExitCode -in @(1641, 3010)) { $State.reboot_required = $true }
            elseif ($State.driver_pending) {
                $DriverService = @(Get-CimInstance Win32_SystemDriver -ErrorAction SilentlyContinue | Where-Object { $_.Name -match '(?i)vbaudio.*cable|vbcable' })
                $MediaDevice = @()
                if (Get-Command Get-PnpDevice -ErrorAction SilentlyContinue) {
                    $MediaDevice = @(Get-PnpDevice -Class MEDIA -PresentOnly -ErrorAction SilentlyContinue | Where-Object { $_.FriendlyName -match '(?i)VB-Audio Virtual Cable' })
                }
                $State.reboot_required = ($DriverService.Count -gt 0 -or $MediaDevice.Count -gt 0)
            }
        } catch {
            $State.driver_pending = $true
            Write-Host "虚拟麦克风尚未完成安装：$($_.Exception.Message)"
            Write-Host '继续安装程序依赖。需要聊天变声时，可重新运行“修复运行环境”完成驱动安装。'
        }
        if ($State.driver_pending) {
            [IO.File]::WriteAllText($Pending, '{"pending":true}', (New-Object Text.UTF8Encoding($false)))
        } else { Remove-Item -LiteralPath $Pending -Force -ErrorAction SilentlyContinue }
    }
    Write-VoiceLabPrerequisiteState $Root $State
    return $State
}

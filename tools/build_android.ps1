#Requires -Version 7.4
<#
.SYNOPSIS
Build and verify a signed release APK using the project's Windows toolchain.
.EXAMPLE
pwsh -NoProfile -File tools/build_android.ps1 -FirstSigningKey
.EXAMPLE
pwsh -NoProfile -File tools/build_android.ps1
#>
[CmdletBinding()]
param(
    [switch] $FirstSigningKey,
    [switch] $Candidate,
    [switch] $Fetch,
    [string] $ToolchainPath,
    [string] $SigningDirectory
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if (-not $IsWindows) { throw 'This builder uses Windows user protection for a local signing password.' }
$root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$toolchain = if ($ToolchainPath) { (Resolve-Path -LiteralPath $ToolchainPath).Path }
             else { Join-Path $root '.local\droid' }
$signing = if ($SigningDirectory) { [IO.Path]::GetFullPath($SigningDirectory) }
           else { Join-Path $env:LOCALAPPDATA 'PlyKeep\signing' }
$keystore = Join-Path $signing 'plykeep.p12'
$passwordFile = Join-Path $signing 'password.dpapi'
$certFile = Join-Path $signing 'certificate.sha256'
$aliasName = 'plykeep'
$python = Join-Path $root '.venv\Scripts\python.exe'
$gradle = Join-Path $toolchain 'gradle\bin\gradle.bat'
$jdk = Join-Path $toolchain 'jdk'
$sdk = Join-Path $toolchain 'sdk'
$buildTools = Join-Path $sdk 'build-tools\36.0.0'
$signer = Join-Path $buildTools 'apksigner.bat'
$jdkKeytool = Join-Path $jdk 'bin\keytool.exe'
$zipalign = Join-Path $buildTools 'zipalign.exe'
$badging = Join-Path $buildTools 'aapt2.exe'

function Assert-LedgerProcess([string] $Step) {
    if ($LASTEXITCODE -ne 0) { throw "$Step failed with exit code $LASTEXITCODE." }
}
function Write-LedgerReceipt([string] $Path, [string] $Text) {
    $writer = [IO.File]::Open($Path, 'CreateNew', 'Write', 'None')
    try { $writer.Write([Text.Encoding]::UTF8.GetBytes($Text + [Environment]::NewLine)) }
    finally { $writer.Dispose() }
}
function Assert-LedgerRelease([string] $Apk) {
    & $zipalign -c -P 16 4 $Apk
    Assert-LedgerProcess 'APK alignment'
    $manifest = & $badging dump badging $Apk
    Assert-LedgerProcess 'APK manifest'
    if ($manifest[0] -notmatch "^package: name='org\.plykeep\.mobile' " -or
        $manifest -match '^application-debuggable' -or
        $manifest -notcontains "targetSdkVersion:'37'" -or
        $manifest -notcontains "minSdkVersion:'28'" -or
        $manifest -notcontains "native-code: 'arm64-v8a' 'x86_64'") {
        throw 'Expected a non-debug PlyKeep release with Pixel and emulator support.'
    }
    $report = (& $python -B tools/check_apk.py $Apk | Out-String) | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0 -or -not $report.ok) { throw ($report.errors -join [Environment]::NewLine) }
    Write-Host "Verified $($report.native_libraries.Count) native libraries, both ABIs and required assets."
}

$environment = @{
    JAVA_HOME = $jdk
    GRADLE_USER_HOME = Join-Path $toolchain 'cache'
    ANDROID_USER_HOME = Join-Path $toolchain 'home'
    ANDROID_HOME = $sdk
    ANDROID_SDK_ROOT = $sdk
    DGT_PYTHON = $python
    PATH = "$jdk\bin;$env:PATH"
}
$previous = @{}
Push-Location -LiteralPath $root
try {
    foreach ($name in $environment.Keys) {
        $previous[$name] = [Environment]::GetEnvironmentVariable($name)
        [Environment]::SetEnvironmentVariable($name, $environment[$name])
    }
    foreach ($exe in $python,$gradle,$signer,$jdkKeytool,$zipalign,$badging) {
        if (-not [IO.File]::Exists($exe)) { throw "Missing Android tool. See the build guide. Expected $exe" }
    }
    $revision = & git rev-parse --short=12 HEAD
    Assert-LedgerProcess 'Reading revision'
    $changed = & git status --porcelain=v1 --untracked-files=all -- android dgtledger tools/prepare_android.py tools/pi_pack.py tools/check_apk.py tools/build_android.ps1 LICENSE NOTICE deploy/notices/android.txt
    Assert-LedgerProcess 'Reading source state'
    if ($changed) { throw 'Commit the Android build inputs before making a versioned package.' }

    $dist = if ($Candidate) { Join-Path $toolchain 'candidates' } else { Join-Path $root 'dist' }
    $name = "plykeep-android-$revision.apk"
    $final = Join-Path $dist $name
    if (Test-Path -LiteralPath $final) { throw "Already exists. Preserve this release at $final" }
    if ($FirstSigningKey) {
        if (Test-Path -LiteralPath $signing) { throw 'A signing directory already exists. Use the existing identity.' }
    } else {
        foreach ($required in $keystore,$passwordFile,$certFile) {
            if (-not [IO.File]::Exists($required)) {
                throw 'Missing signing identity. Recover the original before updating. Use -FirstSigningKey only for the very first installation.'
            }
        }
    }
    $prepareArgs = @('-B', 'tools/prepare_android.py')
    $buildArgs = @('-p','android','--console=plain','app:assembleRelease','app:lintRelease','host:test','app:testDebugUnitTest')
    if ($Fetch) { $prepareArgs += '--fetch' } else { $buildArgs += '--offline' }
    & $python @prepareArgs
    Assert-LedgerProcess 'Preparing Android sources'
    & $gradle @buildArgs
    Assert-LedgerProcess 'Android build and checks'
    $unsigned = Join-Path $root 'android\app\build\outputs\apk\release\app-release-unsigned.apk'
    Assert-LedgerRelease $unsigned
    $work = Join-Path $toolchain ("signed-" + [guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($work)
    $signed = Join-Path $work $name
    # Only keytool and apksigner need access to the password. Neither the build nor
    # the argument list gets it. The encrypted value is bound to this Windows user.
    $passName = 'DGT_SIGN_' + [guid]::NewGuid().ToString('N')
    try {
        if ($FirstSigningKey) {
            [void][IO.Directory]::CreateDirectory($signing)
            $secure = ConvertTo-SecureString -AsPlainText -Force -String (
                [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)))
            Write-LedgerReceipt $passwordFile (ConvertFrom-SecureString -SecureString $secure)
        } else {
            $secure = ConvertTo-SecureString ([IO.File]::ReadAllText($passwordFile).Trim())
        }
        [Environment]::SetEnvironmentVariable($passName, [Net.NetworkCredential]::new('', $secure).Password)
        if ($FirstSigningKey) {
            & $jdkKeytool -genkeypair -alias $aliasName -keyalg RSA -keysize 3072 -validity 10958 -dname 'CN=PlyKeep' -storetype PKCS12 -keystore $keystore -storepass:env $passName -keypass:env $passName -noprompt
            Assert-LedgerProcess 'Making local signing identity'
        }
        & $signer sign --ks $keystore --ks-type PKCS12 --ks-key-alias $aliasName --ks-pass "env:$passName" --key-pass "env:$passName" --v4-signing-enabled false --out $signed $unsigned
        Assert-LedgerProcess 'Signing release'
    } finally {
        [Environment]::SetEnvironmentVariable($passName, $null)
        if (Test-Path Variable:secure) { $secure.Dispose() }
    }
    $verification = & $signer verify --verbose --print-certs $signed
    Assert-LedgerProcess 'Release signature verification'
    $digest = @($verification | Where-Object { $_ -cmatch '^Signer #1 certificate SHA-256 digest: [0-9a-fA-F]{64}$' })
    if ($digest.Count -ne 1 -or $verification -notcontains 'Number of signers: 1') {
        throw 'Expected exactly one Android package signer.'
    }
    $fingerprint = ($digest[0] -split ': ')[-1].ToLowerInvariant()
    if ($FirstSigningKey) { Write-LedgerReceipt $certFile $fingerprint }
    if ([IO.File]::ReadAllText($certFile).Trim() -cne $fingerprint) { throw 'Unexpected signing certificate.' }
    & $zipalign -c -P 16 4 $signed
    Assert-LedgerProcess 'Signed APK alignment'
    [void][IO.Directory]::CreateDirectory($dist)
    [IO.File]::Copy($signed, $final, $false)
    $sha = (Get-FileHash -LiteralPath $final -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($sha -ne (Get-FileHash -LiteralPath $signed -Algorithm SHA256).Hash) { throw 'APK copy failed.' }
    Write-Host "Signed and verified $final"
    Write-Host "Package SHA-256 $sha"
    Write-Host "Certificate SHA-256 $fingerprint"
} finally {
    foreach ($name in $previous.Keys) { [Environment]::SetEnvironmentVariable($name, $previous[$name]) }
    Pop-Location
}

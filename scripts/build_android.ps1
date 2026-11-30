param([switch]$Release)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$root = Split-Path -Parent $PSScriptRoot
$toolsRoot = Join-Path $root '.tooling'
$sdkRoot = Join-Path $toolsRoot 'android-sdk'
$gradleRoot = Join-Path $toolsRoot 'gradle-8.13'
$gradleBat = Join-Path $gradleRoot 'bin\gradle.bat'

New-Item -ItemType Directory -Force -Path $toolsRoot, $sdkRoot | Out-Null

# 1. Bootstrap Gradle 8.13 & Android SDK Command-Line Tools locally in .tooling/ if missing
if (!(Test-Path (Join-Path $sdkRoot 'cmdline-tools\latest\bin\sdkmanager.bat'))) {
    Write-Host '[Android 1/4] Downloading Android Command-Line Tools...'
    $sdkZip = Join-Path $toolsRoot 'android-tools.zip'
    curl.exe -fsSL -o $sdkZip 'https://dl.google.com/android/repository/commandlinetools-win-13114758_latest.zip'
    if ($LASTEXITCODE -ne 0) { throw 'Failed downloading Android CLI tools' }
    $unpack = Join-Path $toolsRoot 'android-unpack'
    if (Test-Path $unpack) { Remove-Item -Recurse -Force $unpack }
    Expand-Archive -LiteralPath $sdkZip -DestinationPath $unpack -Force
    New-Item -ItemType Directory -Force -Path (Join-Path $sdkRoot 'cmdline-tools') | Out-Null
    Move-Item -LiteralPath (Join-Path $unpack 'cmdline-tools') -Destination (Join-Path $sdkRoot 'cmdline-tools\latest') -Force
    Remove-Item -Force $sdkZip -ErrorAction SilentlyContinue
}

if (!(Test-Path $gradleBat)) {
    Write-Host '[Android 2/4] Downloading Gradle 8.13...'
    $gZip = Join-Path $toolsRoot 'gradle.zip'
    curl.exe --retry 5 --retry-delay 2 -fSL -C - -o $gZip 'https://services.gradle.org/distributions/gradle-8.13-bin.zip'
    if ($LASTEXITCODE -ne 0) { throw 'Failed downloading Gradle 8.13' }
    Expand-Archive -LiteralPath $gZip -DestinationPath $toolsRoot -Force
    Remove-Item -Force $gZip -ErrorAction SilentlyContinue
}

$env:ANDROID_HOME = $sdkRoot
$env:ANDROID_SDK_ROOT = $sdkRoot
$env:ANDROID_USER_HOME = Join-Path $toolsRoot 'android-user'
$env:GRADLE_USER_HOME = Join-Path $toolsRoot 'gradle-cache'

$platformDir = Join-Path $sdkRoot 'platforms\android-35'
$btDir = Join-Path $sdkRoot 'build-tools\35.0.0'
if (!(Test-Path $platformDir) -or !(Test-Path $btDir)) {
    Write-Host '[Android 3/4] Installing Android SDK 35 + Build Tools 35.0.0...'
    $sdkmgr = Join-Path $sdkRoot 'cmdline-tools\latest\bin\sdkmanager.bat'
    $licDir = Join-Path $sdkRoot 'licenses'
    New-Item -ItemType Directory -Force -Path $licDir | Out-Null
    Set-Content -LiteralPath (Join-Path $licDir 'android-sdk-license') -Value "`n24333f8a63b6825ea9c5514f83c2829b004d1fee`n8933bad161af4178b1185d1a37fbf41ea5269c55`nd56f5187479451eabf01fb78af6dfcb131a6481e" -Encoding ascii
    cmd /c "(for /L %i in (1,1,40) do @echo y) | `"$sdkmgr`" `"--sdk_root=$sdkRoot`" --licenses >nul 2>&1"
    & $sdkmgr "--sdk_root=$sdkRoot" 'platforms;android-35' 'build-tools;35.0.0' 'platform-tools'
    if ($LASTEXITCODE -ne 0) { throw 'sdkmanager failed installing SDK 35' }
}

$escapedSdk = $sdkRoot.Replace('\', '/').Replace(':', '\:')
Set-Content -LiteralPath (Join-Path $root 'packaging\android\local.properties') -Value "sdk.dir=$escapedSdk" -Encoding ascii

# 2. Sync live web stage assets into Android APK assets/web
$androidWeb = Join-Path $root 'packaging\android\app\src\main\assets\web'
if (Test-Path $androidWeb) { Remove-Item -Recurse -Force $androidWeb }
New-Item -ItemType Directory -Force -Path $androidWeb | Out-Null
Copy-Item -Recurse -Force (Join-Path $root 'lisa_client\web\*') $androidWeb

# 3. Assemble APK via Gradle
$task = if ($Release) { 'assembleRelease' } else { 'assembleDebug' }
Write-Host "[Android 4/4] Building APK ($task)..."
& $gradleBat -p (Join-Path $root 'packaging\android') --no-daemon "-Duser.home=$toolsRoot/java-user" $task '-PlisaVersionName=1.0.2' '-PlisaVersionCode=3'
if ($LASTEXITCODE -ne 0) { throw "Gradle $task failed." }

New-Item -ItemType Directory -Force -Path (Join-Path $root 'dist') | Out-Null
if ($Release) {
    $srcApk = Join-Path $root 'packaging\android\app\build\outputs\apk\release\app-release.apk'
    if (!(Test-Path $srcApk)) {
        $srcApk = Join-Path $root 'packaging\android\app\build\outputs\apk\release\app-release-unsigned.apk'
    }
    $dstApk = Join-Path $root 'dist\LISA-V1.0.2-android.apk'
} else {
    $srcApk = Join-Path $root 'packaging\android\app\build\outputs\apk\debug\app-debug.apk'
    $dstApk = Join-Path $root 'dist\LISA-V1.0.2-debug.apk'
}
Copy-Item -Force $srcApk $dstApk
Write-Host "Built APK: $dstApk"

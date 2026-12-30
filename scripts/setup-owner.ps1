[CmdletBinding(DefaultParameterSetName = 'Setup')]
param(
    [Parameter(ParameterSetName = 'Setup')]
    [ValidatePattern('^[A-Za-z0-9_.-]+$')]
    [string]$Username = 'revanthajoe',

    [Parameter(ParameterSetName = 'Setup')]
    [switch]$GeneratePassword,

    [Parameter(Mandatory, ParameterSetName = 'Retrieve')]
    [switch]$CopyGeneratedPassword
)

$ErrorActionPreference = 'Stop'
$workspace = Split-Path $PSScriptRoot -Parent
$vault = Join-Path $env:LOCALAPPDATA 'NexMarket'
$passwordFile = Join-Path $vault 'owner-password.dpapi'

if ($CopyGeneratedPassword) {
    $saved = ConvertTo-SecureString (Get-Content -LiteralPath $passwordFile -Raw).Trim()
    [Net.NetworkCredential]::new('', $saved).Password | Set-Clipboard
    Write-Output 'Owner password copied to the local clipboard.'
    return
}

function Get-Setting($File, $Name) {
    if (Test-Path -LiteralPath $File) {
        $line = Get-Content -LiteralPath $File | Where-Object { $_ -match "^\s*$Name\s*=" } | Select-Object -Last 1
        if ($line) { return ($line -split '=', 2)[1].Trim().Trim('"').Trim("'") }
    }
    return ''
}

function Set-Settings($File, $Values) {
    $lines = @()
    if (Test-Path -LiteralPath $File) { $lines = @(Get-Content -LiteralPath $File) }
    foreach ($name in $Values.Keys) {
        $lines = @($lines | Where-Object { $_ -notmatch "^\s*$name\s*=" })
        $lines += "$name=$($Values[$name])"
    }
    $temporary = "$File.$([guid]::NewGuid().ToString('N')).tmp"
    try {
        [IO.File]::WriteAllLines($temporary, [string[]]$lines)
        [IO.File]::Move($temporary, $File, $true)
    } finally {
        Remove-Item -LiteralPath $temporary -ErrorAction SilentlyContinue
    }
}

$backendFile = Join-Path $workspace 'backend/.env'
$frontendFile = Join-Path $workspace 'frontend/.env.local'
$appKey = Get-Setting $backendFile 'APP_API_KEY'
$frontendKey = Get-Setting $frontendFile 'APP_API_KEY'
if ($appKey -and $frontendKey -and $appKey -cne $frontendKey) {
    throw 'The existing frontend and backend app keys differ. Resolve their configuration before running setup.'
}
if (!$appKey) { $appKey = $frontendKey }
if (!$appKey) { $appKey = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)) }

$sessionSecret = Get-Setting $frontendFile 'SESSION_SECRET'
if ($sessionSecret.Length -lt 32) {
    $sessionSecret = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
}

$hash = Get-Setting $frontendFile 'ADMIN_PASSWORD_HASH'
$existingUsername = Get-Setting $frontendFile 'ADMIN_USERNAME'
if ($hash -and $existingUsername -and $existingUsername -cne $Username) {
    throw 'The requested username differs from the configured owner.'
}
if (!$hash) {
    $securePassword = if ($GeneratePassword) {
        $generated = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(24))
        ConvertTo-SecureString -String $generated -AsPlainText -Force
    } else {
        Read-Host -Prompt 'NexMarket owner password' -AsSecureString
    }
    if ($securePassword.Length -lt 12) { throw 'Use an owner password of at least 12 characters.' }
    $hashHelper = Join-Path $workspace 'frontend/scripts/hash-password.mjs'
    $hash = [Net.NetworkCredential]::new('', $securePassword).Password | node $hashHelper
    if ($LASTEXITCODE -or $hash -notmatch '^scrypt\$[0-9a-f]+\$[0-9a-f]+$') { throw 'Could not hash the owner password.' }
    if ($GeneratePassword) {
        New-Item -ItemType Directory -Force -Path $vault | Out-Null
        ConvertFrom-SecureString -SecureString $securePassword | Set-Content -LiteralPath $passwordFile
    }
}

Set-Settings $backendFile ([ordered]@{ APP_API_KEY = $appKey; ALLOW_INSECURE_DEV_AUTH = 'false' })
Set-Settings $frontendFile ([ordered]@{
    ADMIN_USERNAME = $Username
    ADMIN_PASSWORD_HASH = $hash.Replace('\$', '$').Replace('$', '\$')
    SESSION_SECRET = $sessionSecret
    APP_API_KEY = $appKey
    ALLOW_INSECURE_DEV_AUTH = 'false'
    NEXT_PUBLIC_API_URL = '/api/backend'
})
Write-Output "Owner configured for $Username. Restart the local API and frontend to apply the settings."
if ($GeneratePassword -and (Test-Path -LiteralPath $passwordFile)) {
    Write-Output 'To retrieve the generated password on this Windows account, run scripts/setup-owner.ps1 -CopyGeneratedPassword.'
}

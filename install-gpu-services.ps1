#Requires -Version 7
#Requires -RunAsAdministrator
<#
.SYNOPSIS
    Installs and configures the local llama.cpp GPU embedding and reranking Windows services
    on HART-DESKTOP (llama-embedding :8711, llama-reranker :8712, llama-embedding-text :8713),
    grants non-elevated start/stop/query DACL to HART-DESKTOP\ahart so chess-gpu.ps1 works
    without UAC elevation, and verifies each endpoint.
#>
[CmdletBinding()]
param(
    [string]$ModelsDir = 'E:\Models\Active',
    [string]$LlamaDist = 'D:\Libraries\llama.cpp-dist\889edf43d',
    [string]$NssmExe   = 'D:\NSSM\nssm-2.24\win64\nssm.exe',
    [string]$LogRoot   = 'E:\Data\Laplace\services\llama',
    [string]$OperatorAccount = 'HART-DESKTOP\ahart',
    [string]$Key = $env:CODESEARCH_KEY
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

if (-not $Key) { throw 'CODESEARCH_KEY is not set (or pass -Key): the key the services require, the one code-search sends' }
$llamaServer = Join-Path $LlamaDist 'llama-server.exe'
if (-not (Test-Path -LiteralPath $llamaServer)) { throw "Missing llama-server.exe at $llamaServer" }
if (-not (Test-Path -LiteralPath $NssmExe))     { throw "Missing nssm.exe at $NssmExe" }

$services = [ordered]@{
    'llama-embedding' = @{
        DisplayName = 'Laplace Code Embedding (jina-code-embeddings-1.5b :8711)'
        Model       = Join-Path $ModelsDir 'jina-code-embeddings-1.5b-Q8_0.gguf'
        Port        = 8711
        ModeArgs    = '--embedding --pooling last'
        LogDir      = Join-Path $LogRoot 'Embedding'
        TestPath    = '/v1/embeddings'
        TestBody    = '{"input":["int main(void){return 0;}"]}'
    }
    'llama-reranker' = @{
        DisplayName = 'Laplace Cross-Encoder Reranker (Qwen3-Reranker-0.6B :8712)'
        Model       = Join-Path $ModelsDir 'Qwen3-Reranker-0.6B-Q8_0.gguf'
        Port        = 8712
        ModeArgs    = '--reranking --pooling rank'
        LogDir      = Join-Path $LogRoot 'Reranker'
        TestPath    = '/v1/rerank'
        TestBody    = '{"query":"database","documents":["PostgreSQL stores rows","a cat sat"]}'
    }
    'llama-embedding-text' = @{
        DisplayName = 'Laplace Prose Embedding (Qwen3-Embedding-0.6B :8713)'
        Model       = Join-Path $ModelsDir 'Qwen3-Embedding-0.6B-Q8_0.gguf'
        Port        = 8713
        ModeArgs    = '--embedding --pooling last'
        LogDir      = Join-Path $LogRoot 'EmbeddingText'
        TestPath    = '/v1/embeddings'
        TestBody    = '{"input":["tier zero codepoints on the S3"]}'
    }
}

$sid = (New-Object Security.Principal.NTAccount $OperatorAccount).Translate([Security.Principal.SecurityIdentifier]).Value
$ace = "(A;;RPWPLCLO;;;$sid)"

foreach ($name in $services.Keys) {
    $svc = $services[$name]
    if (-not (Test-Path -LiteralPath $svc.Model)) {
        throw "Missing GGUF model for ${name}: $($svc.Model)"
    }
    New-Item -ItemType Directory -Force -Path $svc.LogDir | Out-Null

    $existing = Get-Service -Name $name -ErrorAction SilentlyContinue
    if ($existing) {
        if ($existing.Status -ne 'Stopped') {
            Stop-Service -Name $name -Force -ErrorAction SilentlyContinue
        }
    } else {
        & $NssmExe install $name $llamaServer | Out-Null
    }

    $appArgs = "-m `"$($svc.Model)`" --host 0.0.0.0 --port $($svc.Port) --api-key $Key $($svc.ModeArgs) -ngl 99 -fa on -ctk q8_0 -ctv q8_0 -np 8 -c 8192 -b 1024 -ub 1024 -t 24 -tb 24 --no-webui"

    & $NssmExe set $name Application $llamaServer | Out-Null
    & $NssmExe set $name AppDirectory $LlamaDist | Out-Null
    & $NssmExe set $name AppParameters $appArgs | Out-Null
    & $NssmExe set $name DisplayName $svc.DisplayName | Out-Null
    & $NssmExe set $name Start SERVICE_AUTO_START | Out-Null
    & $NssmExe set $name AppStdout (Join-Path $svc.LogDir 'stdout.log') | Out-Null
    & $NssmExe set $name AppStderr (Join-Path $svc.LogDir 'stderr.log') | Out-Null
    & $NssmExe set $name AppRotateFiles 1 | Out-Null
    & $NssmExe set $name AppRotateOnline 1 | Out-Null
    & $NssmExe set $name AppRotateBytes 10485760 | Out-Null

    $sd = ((sc.exe sdshow $name) -join '').Trim()
    if ($sd -notmatch "\(A;;[A-Z]*;;;$([regex]::Escape($sid))\)") {
        $newSd = if ($sd -match 'S:') { $sd -replace 'S:', "${ace}S:" } else { $sd + $ace }
        sc.exe sdset $name $newSd | Out-Null
        Write-Host "Granted non-elevated start/stop/query DACL on $name to $OperatorAccount" -ForegroundColor Cyan
    }

    Start-Service -Name $name
    Write-Host "Started $name on port $($svc.Port)" -ForegroundColor Green
}

$headers = @{ Authorization = "Bearer $Key" }
foreach ($name in $services.Keys) {
    $svc = $services[$name]
    $deadline = (Get-Date).AddSeconds(60)
    $ok = $false
    while (-not $ok -and (Get-Date) -lt $deadline) {
        try {
            $sw = [Diagnostics.Stopwatch]::StartNew()
            $null = Invoke-RestMethod -Uri "http://127.0.0.1:$($svc.Port)$($svc.TestPath)" -Method Post -ContentType 'application/json' -Headers $headers -Body $svc.TestBody -TimeoutSec 15
            Write-Host ("VERIFIED {0,-22} :{1} in {2} ms" -f $name, $svc.Port, $sw.ElapsedMilliseconds) -ForegroundColor Green
            $ok = $true
        } catch {
            Start-Sleep -Seconds 2
        }
    }
    if (-not $ok) {
        throw "Service $name on port $($svc.Port) failed verification within 60s."
    }
}

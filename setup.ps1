# Instalador de Sintia para Windows 10/11.
# Acepta los mismos modificadores --model/--regenerate que setup.sh.
# Whisper.cpp transcribe las frases completas; Vosk conserva la escucha continua y el respaldo.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'Continue'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

# Se procesa $args manualmente para aceptar literalmente --model, --modelo, etc.
$Recreate = $false
$NoVoice = $false
$SkipApiKey = $false
$WhisperModel = ''
$ModelSelected = $false
$RegenerateOnly = $false
$ListModels = $false
for ($i = 0; $i -lt $args.Count; $i++) {
    $Arg = [string]$args[$i]
    switch -Regex ($Arg.ToLowerInvariant()) {
        '^--recreate$' { $Recreate = $true; break }
        '^--no-voice$' { $NoVoice = $true; break }
        '^--skip-api-key$' { $SkipApiKey = $true; break }
        '^--(model|modelo)$' {
            if ($i + 1 -ge $args.Count) { throw "Falta el nombre del modelo después de $Arg" }
            $i++; $WhisperModel = [string]$args[$i]; $ModelSelected = $true; break
        }
        '^--(regenerate|regenerate-model|regenerar-modelo)$' {
            if ($i + 1 -ge $args.Count) { throw "Falta el nombre del modelo después de $Arg" }
            $i++; $WhisperModel = [string]$args[$i]; $ModelSelected = $true; $RegenerateOnly = $true; break
        }
        '^--list-models$' { $ListModels = $true; break }
        '^(--help|-h)$' {
            Write-Host @'
Uso:
  .\setup.ps1                              instalación normal
  .\setup.ps1 --model tiny                 instalar y activar Tiny Q5_1
  .\setup.ps1 --modelo base                alias en español
  .\setup.ps1 --regenerate base            cambiar modelo sin reinstalar
  .\setup.ps1 --regenerar-modelo small     alias en español
  .\setup.ps1 --model vosk                 usar Vosk sin Whisper
  .\setup.ps1 --list-models                listar modelos disponibles/descargados
  .\setup.ps1 --recreate                   reconstruir el entorno virtual
  .\setup.ps1 --no-voice                   omitir configuración de voz
  .\setup.ps1 --skip-api-key               no solicitar la clave API
  .\setup.ps1 --help                       mostrar esta ayuda

Modelos:
  tiny / tiny-q5_1       Q5_1; menor consumo, recomendado para Pi 4 de 2 GB
  base / base-q5_1       Q5_1; probar en Pi 4 de 8 GB
  small / small-q5_1     Q5_1; experimental y más exigente
  vosk                   desactivar Whisper y usar Vosk
  tiny-full/base-full/small-full  variantes sin cuantizar

Los modelos Whisper se guardan en .\models\whisper.
La opción --regenerate solo cambia el modelo; requiere una instalación previa.
Durante tareas largas se muestra un indicador animado; las descargas muestran
el progreso que proporciona PowerShell.
'@
            exit 0
        }
        default { throw "Opción desconocida: $Arg. Usa --help." }
    }
}

$ModelDir = Join-Path $Root 'models\whisper'
$ModelMap = @{
    'vosk' = ''; 'off' = ''; 'none' = ''
    'tiny' = 'ggml-tiny-q5_1.bin'; 'tiny-q5_1' = 'ggml-tiny-q5_1.bin'
    'base' = 'ggml-base-q5_1.bin'; 'base-q5_1' = 'ggml-base-q5_1.bin'
    'small' = 'ggml-small-q5_1.bin'; 'small-q5_1' = 'ggml-small-q5_1.bin'
    'tiny-full' = 'ggml-tiny.bin'; 'tiny-fp16' = 'ggml-tiny.bin'
    'base-full' = 'ggml-base.bin'; 'base-fp16' = 'ggml-base.bin'
    'small-full' = 'ggml-small.bin'; 'small-fp16' = 'ggml-small.bin'
}
if ($ListModels) {
    Write-Host 'Modelos Whisper.cpp multilingües:'
    Write-Host '  tiny       Q5_1, ~32 MB (menor consumo; Pi 4 de 2 GB)'
    Write-Host '  vosk       desactivar Whisper y volver al motor Vosk'
    Write-Host '  base       Q5_1, ~60 MB (probar Pi 4 de 8 GB)'
    Write-Host '  small      Q5_1, ~181 MB (experimental)'
    Write-Host '  tiny-full, base-full, small-full (sin cuantizar)'
    Write-Host "`nDescargados:"
    if (Test-Path $ModelDir) {
        Get-ChildItem -Path $ModelDir -Filter '*.bin' -File | ForEach-Object { Write-Host ("  {0} ({1:N0} bytes)" -f $_.Name, $_.Length) }
    } else { Write-Host '  (ninguno)' }
    exit 0
}

function Write-Step([string]$Message) { Write-Host "`n==> $Message" -ForegroundColor Cyan }
function Invoke-WithSpinner([string]$Message, [scriptblock]$Action, [object[]]$ArgumentList = @()) {
    $Job = Start-Job -ScriptBlock $Action -ArgumentList $ArgumentList
    $Frames = @('|', '/', '-', '\\')
    $Index = 0
    try {
        while ($Job.State -in @('NotStarted', 'Running')) {
            Write-Host ("`r{0} {1}" -f $Message, $Frames[$Index % $Frames.Count]) -NoNewline -ForegroundColor Cyan
            $Index++
            Start-Sleep -Milliseconds 120
        }
        $Output = Receive-Job -Job $Job -ErrorAction Continue
        if ($Job.State -ne 'Completed') { throw "Falló la tarea: $Message" }
        Write-Host ("`r{0} [OK]" -f $Message) -ForegroundColor Green
        if ($null -ne $Output) { $Output | ForEach-Object { Write-Output $_ } }
    } finally {
        Remove-Job -Job $Job -Force -ErrorAction SilentlyContinue
    }
}
function Invoke-Download([string]$Url, [string]$Destination) {
    $Parent = Split-Path -Parent $Destination
    New-Item -ItemType Directory -Force -Path $Parent | Out-Null
    if ((Test-Path $Destination) -and (Get-Item $Destination).Length -gt 0) { return }
    $Part = "$Destination.part"
    for ($Attempt = 1; $Attempt -le 5; $Attempt++) {
        try {
            Invoke-WithSpinner ("Descargando {0}" -f (Split-Path -Leaf $Destination)) {
                param($DownloadUrl, $PartialPath)
                Invoke-WebRequest -Uri $DownloadUrl -OutFile $PartialPath -UseBasicParsing
            } @($Url, $Part)
            if (-not (Test-Path $Part) -or (Get-Item $Part).Length -eq 0) { throw 'La descarga quedó vacía.' }
            Move-Item -Force $Part $Destination
            return
        } catch {
            if ($Attempt -eq 5) { throw }
            Start-Sleep -Seconds ([Math]::Min(2 * $Attempt, 10))
        }
    }
}

if ($ModelSelected) {
    $Key = $WhisperModel.ToLowerInvariant()
    if (-not $ModelMap.ContainsKey($Key)) { throw "Modelo no reconocido: $WhisperModel. Usa --list-models." }
    $WhisperFile = $ModelMap[$Key]
    $ConfigDir = Join-Path $env:APPDATA 'Sintia'
    New-Item -ItemType Directory -Force -Path $ConfigDir | Out-Null
    $EnvFile = Join-Path $ConfigDir 'env'
    if (-not (Test-Path $EnvFile)) { New-Item -ItemType File -Path $EnvFile | Out-Null }
    if ($WhisperFile) {
        $WhisperUrl = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/$WhisperFile"
        $WhisperPath = Join-Path $ModelDir $WhisperFile
        Write-Step "Descargando/seleccionando modelo Whisper.cpp: $WhisperModel"
        Invoke-Download $WhisperUrl $WhisperPath
        $Lines = @(Get-Content $EnvFile | ForEach-Object { $_ -replace "^\uFEFF", "" } | Where-Object { $_ -notmatch '^\s*(SINTIA_WHISPER_MODEL|SINTIA_ASR_THREADS)=' })
        $Lines += ('SINTIA_WHISPER_MODEL="{0}"' -f $WhisperPath)
        $Lines += 'SINTIA_ASR_THREADS="2"'
        Set-Content -Encoding UTF8 -Path $EnvFile -Value $Lines
        Write-Host "Whisper activado: $WhisperPath" -ForegroundColor Green
    } else {
        $Lines = @(Get-Content $EnvFile | ForEach-Object { $_ -replace "^\uFEFF", "" } | Where-Object { $_ -notmatch '^\s*(SINTIA_WHISPER_MODEL|SINTIA_ASR_THREADS)=' })
        Set-Content -Encoding UTF8 -Path $EnvFile -Value $Lines
        Write-Host 'Whisper desactivado; Sintia usará Vosk.' -ForegroundColor Green
    }
}

if ($RegenerateOnly) {
    if ($WhisperFile) {
        $ExistingVenvPython = Join-Path $Root '.venv\Scripts\python.exe'
        if (-not (Test-Path $ExistingVenvPython)) { throw 'Primero ejecuta .\setup.ps1 --model tiny para instalar Sintia y su motor Whisper.' }
        & $ExistingVenvPython -c 'import pywhispercpp, numpy' | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'Falta pywhispercpp. Ejecuta .\setup.ps1 --model tiny para completar la instalación.' }
        Write-Host "Modelo cambiado a $WhisperModel. Reinicia Sintia para cargarlo." -ForegroundColor Green
    } else {
        Write-Host 'Whisper desactivado; Sintia usará Vosk. Reinicia Sintia.' -ForegroundColor Green
    }
    exit 0
}

Write-Step 'Comprobando Python'
$Python = Get-Command py -ErrorAction SilentlyContinue
if ($Python) {
    & py -3 -c "import sys; assert sys.version_info >= (3,10), 'Sintia necesita Python 3.10 o superior'"
    if ($LASTEXITCODE -ne 0) { throw 'Instala Python 3.10 o superior desde python.org e incluye Tcl/Tk.' }
    $Py = 'py'; $PyArgs = @('-3')
} else {
    $Python = Get-Command python -ErrorAction SilentlyContinue
    if (-not $Python) { throw 'No encuentro Python. Instala Python 3.10+ y activa Add Python to PATH.' }
    & python -c "import sys; assert sys.version_info >= (3,10), 'Sintia necesita Python 3.10 o superior'"
    if ($LASTEXITCODE -ne 0) { throw 'Instala Python 3.10 o superior.' }
    $Py = 'python'; $PyArgs = @()
}

$VenvPython = Join-Path $Root '.venv\Scripts\python.exe'
Write-Step 'Preparando entorno virtual'
if ($Recreate -and (Test-Path (Join-Path $Root '.venv'))) { Remove-Item -Recurse -Force (Join-Path $Root '.venv') }
if (-not (Test-Path $VenvPython)) {
    Invoke-WithSpinner 'Creando entorno virtual' { param($PythonCommand, $PythonArgs, $WorkingRoot) & $PythonCommand @PythonArgs -m venv (Join-Path $WorkingRoot '.venv'); if ($LASTEXITCODE -ne 0) { throw 'No pude crear el entorno virtual.' } } @($Py, $PyArgs, $Root)
}
Invoke-WithSpinner 'Actualizando pip' { param($PythonExe) & $PythonExe -m pip install --upgrade pip; if ($LASTEXITCODE -ne 0) { throw 'No pude actualizar pip.' } } @($VenvPython)
Invoke-WithSpinner 'Instalando dependencias Python' { param($PythonExe, $WorkingRoot) & $PythonExe -m pip install --retries 5 --timeout 30 -r (Join-Path $WorkingRoot 'requirements-windows.txt'); if ($LASTEXITCODE -ne 0) { throw 'Falló la instalación de dependencias Python.' } } @($VenvPython, $Root)

Write-Step 'Descargando el modelo Vosk (detección de activación y respaldo)'
$VoskName = 'vosk-model-small-es-0.42'
$VoskDir = Join-Path $Root $VoskName
$VoskZip = Join-Path $Root "downloads\$VoskName.zip"
if (-not (Test-Path (Join-Path $VoskDir 'am'))) {
    Invoke-Download "https://alphacephei.com/vosk/models/$VoskName.zip" $VoskZip
    Invoke-WithSpinner 'Extrayendo el modelo Vosk' { param($ArchivePath, $DestinationPath) Expand-Archive -Path $ArchivePath -DestinationPath $DestinationPath -Force } @($VoskZip, $Root)
}

if (-not $NoVoice) {
    Write-Step 'Configurando voz de Windows'
    Write-Host 'Se usará la voz del sistema mediante SAPI (pyttsx3). Piper/onnxruntime no es obligatorio.' -ForegroundColor Gray
}

Write-Step 'Creando configuración local'
Write-Progress -Activity 'Instalando Sintia' -Status 'Preparando configuración local' -PercentComplete 85
$ConfigDir = Join-Path $env:APPDATA 'Sintia'
New-Item -ItemType Directory -Force -Path $ConfigDir | Out-Null
$EnvFile = Join-Path $ConfigDir 'env'
if (-not (Test-Path $EnvFile)) {
    @'
# Configuración local de Sintia. No compartas este archivo.
ANTHROPIC_API_KEY=
# SINTIA_MODEL=claude-haiku-5-5
# SINTIA_FOLLOWUP=6
# SINTIA_SPEED=1.0
# SINTIA_REMEMBER=1
# SINTIA_BARGE_THRESHOLD=0.028
# SINTIA_WHISPER_MODEL=C:\ruta\al\modelo\ggml-tiny-q5_1.bin
'@ | Set-Content -Encoding UTF8 $EnvFile
} elseif ((Get-Content $EnvFile -Raw) -notmatch '(?m)^\s*ANTHROPIC_API_KEY=') {
    Add-Content -Encoding UTF8 -Path $EnvFile -Value 'ANTHROPIC_API_KEY='
}
& icacls $EnvFile /inheritance:r /grant:r "$($env:USERNAME):(R,W)" | Out-Null
if (-not $SkipApiKey) {
    $Current = Get-Content $EnvFile -Raw
    if ($Current -notmatch '(?m)^ANTHROPIC_API_KEY=.+') {
        $Secure = Read-Host 'Pega tu clave ANTHROPIC_API_KEY (Enter para configurarla después)' -AsSecureString
        if ($Secure.Length -gt 0) {
            $Ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($Secure)
            try { $ApiKey = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($Ptr) }
            finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($Ptr) }
            $Lines = @(Get-Content $EnvFile | ForEach-Object { if ($_ -match '^ANTHROPIC_API_KEY=') { "ANTHROPIC_API_KEY=$ApiKey" } else { $_ } })
            Set-Content -Encoding UTF8 -Path $EnvFile -Value $Lines
        }
    }
}

Write-Progress -Activity 'Instalando Sintia' -Completed
Write-Step 'Comprobación final'
Invoke-WithSpinner 'Ejecutando diagnóstico de Sintia' { param($PythonExe, $WorkingRoot) & $PythonExe (Join-Path $WorkingRoot 'sintia.py') --doctor; if ($LASTEXITCODE -ne 0) { throw 'El diagnóstico encontró elementos por revisar.' } } @($VenvPython, $Root)
if ($ModelSelected -and $WhisperFile) {
    Write-Host "Whisper integrado y seleccionado: $WhisperPath" -ForegroundColor Green
} elseif ($ModelSelected) {
    Write-Host 'Motor seleccionado: Vosk' -ForegroundColor Green
}
Write-Host "`nInstalación terminada. Para abrir Sintia:`n  .\.venv\Scripts\python.exe .\sintia.py" -ForegroundColor Green

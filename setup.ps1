# Instalador de Sintia para Windows 10/11.
# Acepta los mismos modificadores --model/--regenerate que setup.sh.
# Whisper.cpp transcribe las frases completas; Vosk conserva la escucha continua y el respaldo.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'Continue'
# Fuerza UTF-8 en la salida del instalador y en los procesos Python hijos.
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[Console]::OutputEncoding = $Utf8NoBom
$OutputEncoding = $Utf8NoBom
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root
$SetupArgs = @($args | ForEach-Object { [string]$_ })
$GuiWorker = $SetupArgs -contains '--gui-worker'
$NoGui = $SetupArgs -contains '--no-gui'
$SetupArgs = @($SetupArgs | Where-Object { $_ -notin @('--gui-worker', '--no-gui') })
$IsHelp = $SetupArgs -contains '--help' -or $SetupArgs -contains '-h'
$IsListModels = $SetupArgs -contains '--list-models'
if ($SetupArgs -contains '--compile-linux') {
    throw 'Este instalador solo compila para Windows. Para Linux, ejecuta ./setup.sh --compile-linux.'
}
if (-not $GuiWorker -and -not $NoGui -and -not $IsHelp -and -not $IsListModels) {
    $GuiPython = Get-Command py -ErrorAction SilentlyContinue
    $GuiPythonArgs = @()
    if ($GuiPython) {
        $GuiPythonArgs = @('-3')
        $GuiPythonCommand = 'py'
    } else {
        $GuiPython = Get-Command python -ErrorAction SilentlyContinue
        if (-not $GuiPython) { throw 'No encuentro Python 3.10+ para abrir la interfaz gráfica.' }
        $GuiPythonCommand = 'python'
    }
    & $GuiPythonCommand @GuiPythonArgs -c 'import tkinter' 2>$null
    if ($LASTEXITCODE -eq 0) {
        $GuiScript = Join-Path $Root 'setup_gui.py'
        & $GuiPythonCommand @GuiPythonArgs $GuiScript '--root' $Root '--platform' 'windows' '--' @SetupArgs
        exit $LASTEXITCODE
    }
    Write-Warning 'Tkinter no está disponible en este Python; continuaré en terminal. Reinstala Python incluyendo Tcl/Tk para habilitar la interfaz.'
}

# Se procesa $args manualmente para aceptar literalmente --model, --modelo, etc.
$Recreate = $false
$NoVoice = $false
$SkipApiKey = $false
$WhisperModel = ''
$ModelSelected = $false
$RegenerateOnly = $false
$ListModels = $false
$PcProfile = $false
$PerformanceTest = $false
$CompileRequested = $false
$CompilePlatform = ''
for ($i = 0; $i -lt $SetupArgs.Count; $i++) {
    $Arg = [string]$SetupArgs[$i]
    switch -Regex ($Arg.ToLowerInvariant()) {
        '^--recreate$' { $Recreate = $true; break }
        '^--no-voice$' { $NoVoice = $true; break }
        '^--skip-api-key$' { $SkipApiKey = $true; break }
        '^--(model|modelo)$' {
            if ($i + 1 -ge $SetupArgs.Count) { throw "Falta el nombre del modelo después de $Arg" }
            $i++; $WhisperModel = [string]$SetupArgs[$i]; $ModelSelected = $true; break
        }
        '^--(regenerate|regenerate-model|regenerar-modelo)$' {
            if ($i + 1 -ge $SetupArgs.Count) { throw "Falta el nombre del modelo después de $Arg" }
            $i++; $WhisperModel = [string]$SetupArgs[$i]; $ModelSelected = $true; $RegenerateOnly = $true; break
        }
        '^--pc$' { $PcProfile = $true; break }
        '^-p$' { $PerformanceTest = $true; break }
        '^--compile$' { $CompileRequested = $true; $CompilePlatform = 'windows'; break }
        '^--compile-windows$' { $CompileRequested = $true; $CompilePlatform = 'windows'; break }
        '^--compile-linux$' { $CompileRequested = $true; $CompilePlatform = 'linux'; break }
        '^--list-models$' { $ListModels = $true; break }
        '^(--help|-h)$' {
            Write-Host @'
Uso:
  .\setup.ps1                              instalación normal
  .\setup.ps1 --model tiny                 instalar y activar Tiny Q5_1
  .\setup.ps1 --pc                         perfil PC: Whisper Large-v3 Turbo Q5_0
  .\setup.ps1 --pc -p                      medir el equipo y ajustar Whisper
  .\setup.ps1 --compile                    instalar la app compilada para Windows
  .\setup.ps1 --compile-windows --pc -p    compilar Windows y calibrar Whisper
  .\setup.ps1 --modelo base                alias en español
  .\setup.ps1 --regenerate base            cambiar modelo sin reinstalar
  .\setup.ps1 --regenerar-modelo small     alias en español
  .\setup.ps1 --model vosk                 usar Vosk sin Whisper
  .\setup.ps1 --list-models                listar modelos disponibles/descargados
  .\setup.ps1 --recreate                   reconstruir el entorno virtual
  .\setup.ps1 --no-voice                   omitir configuración de voz
  .\setup.ps1 --skip-api-key               no solicitar la clave API
  .\setup.ps1 --no-gui                      usar el instalador de terminal
  .\setup.ps1 --help                       mostrar esta ayuda

Modelos:
  tiny / tiny-q5_1       Q5_1; menor consumo, recomendado para Pi 4 de 2 GB
  base / base-q5_1       Q5_1; probar en Pi 4 de 8 GB
  small / small-q5_1     Q5_1; experimental y más exigente
  large-v3-turbo / turbo Q5_0; ~550 MB, requiere más CPU y memoria
  vosk                   desactivar Whisper y usar Vosk
  tiny-full/base-full/small-full  variantes sin cuantizar

Los modelos Whisper se guardan en .\models\whisper.
La opción --regenerate solo cambia el modelo; requiere una instalación previa.
Durante tareas largas se muestra un indicador animado; las descargas muestran
un indicador circular y su avance. Usa --no-gui para instalar desde la terminal.
'@
            exit 0
        }
        default { throw "Opción desconocida: $Arg. Usa --help." }
    }
}

$ModelDir = Join-Path $Root 'models\whisper'
$WhisperRevision = '5359861c739e955e79d9a303bcbc70fb988958b1'
$ModelMap = @{
    'vosk' = ''; 'off' = ''; 'none' = ''
    'tiny' = 'ggml-tiny-q5_1.bin'; 'tiny-q5_1' = 'ggml-tiny-q5_1.bin'
    'base' = 'ggml-base-q5_1.bin'; 'base-q5_1' = 'ggml-base-q5_1.bin'
    'small' = 'ggml-small-q5_1.bin'; 'small-q5_1' = 'ggml-small-q5_1.bin'
    'tiny-full' = 'ggml-tiny.bin'; 'tiny-fp16' = 'ggml-tiny.bin'
    'base-full' = 'ggml-base.bin'; 'base-fp16' = 'ggml-base.bin'
    'small-full' = 'ggml-small.bin'; 'small-fp16' = 'ggml-small.bin'
    'large-v3-turbo' = 'ggml-large-v3-turbo-q5_0.bin'; 'turbo' = 'ggml-large-v3-turbo-q5_0.bin'
}
$ModelSha256 = @{
    'ggml-tiny-q5_1.bin' = '818710568da3ca15689e31a743197b520007872ff9576237bda97bd1b469c3d7'
    'ggml-base-q5_1.bin' = '422f1ae452ade6f30a004d7e5c6a43195e4433bc370bf23fac9cc591f01a8898'
    'ggml-small-q5_1.bin' = 'ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb'
    'ggml-tiny.bin' = 'be07e048e1e599ad46341c8d2a135645097a538221678b7acdd1b1919c6e1b21'
    'ggml-base.bin' = '60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe'
    'ggml-small.bin' = '1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b'
    'ggml-large-v3-turbo-q5_0.bin' = '394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2'
}

if ($CompileRequested -and $CompilePlatform -ne 'windows') {
    throw 'Este instalador solo compila para Windows. Para Linux, ejecuta ./setup.sh --compile-linux.'
}
if ($CompileRequested -and ($RegenerateOnly -or $ListModels)) {
    throw '--compile no se combina con --regenerate ni --list-models.'
}
if ($PcProfile) {
    if ($ModelSelected -or $ListModels) { throw '--pc no se combina con --model, --regenerate ni --list-models.' }
    $WhisperModel = 'large-v3-turbo'
    $ModelSelected = $true
}
if ($PerformanceTest -and -not $PcProfile) { throw '-p requiere --pc.' }
if ($ListModels) {
    Write-Host 'Modelos Whisper.cpp multilingües:'
    Write-Host '  tiny       Q5_1, ~32 MB (menor consumo; Pi 4 de 2 GB)'
    Write-Host '  vosk       desactivar Whisper y volver al motor Vosk'
    Write-Host '  base       Q5_1, ~60 MB (probar Pi 4 de 8 GB)'
    Write-Host '  small      Q5_1, ~181 MB (experimental)'
    Write-Host '  large-v3-turbo / turbo  Q5_0, ~550 MB (PC; más preciso y exigente)'
    Write-Host '  tiny-full, base-full, small-full (sin cuantizar)'
    Write-Host "`nDescargados:"
    if (Test-Path $ModelDir) {
        Get-ChildItem -Path $ModelDir -Filter '*.bin' -File | ForEach-Object { Write-Host ("  {0} ({1:N0} bytes)" -f $_.Name, $_.Length) }
    } else { Write-Host '  (ninguno)' }
    exit 0
}

$Key = ''
$WhisperFile = ''
if ($ModelSelected) {
    $Key = $WhisperModel.ToLowerInvariant()
    if (-not $ModelMap.ContainsKey($Key)) { throw "Modelo no reconocido: $WhisperModel. Usa --list-models." }
    $WhisperFile = $ModelMap[$Key]
}
if ($PerformanceTest -and -not $WhisperFile) { throw '-p requiere un modelo Whisper; el perfil --pc ya lo selecciona.' }
if ($GuiWorker) {
    [Console]::Error.WriteLine('SINTIA_GUI_EVENT:{"type":"stage","message":"Comprobando Python"}')
}
Write-Host "`n==> Comprobando Python" -ForegroundColor Cyan
$Python = Get-Command py -ErrorAction SilentlyContinue
if ($Python) {
    $Py = 'py'
    $PreferredVersion = ''
    $ProbePreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    foreach ($Version in @('3.12', '3.11', '3.10')) {
        & py "-$Version" -c "import sys; raise SystemExit(0)" 2>$null
        if ($LASTEXITCODE -eq 0) { $PreferredVersion = $Version; break }
    }
    $ErrorActionPreference = $ProbePreference
    if (-not $PreferredVersion) {
        if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
            throw 'No encuentro Python 3.10-3.12 ni winget para instalar una versión compatible.'
        }
        Write-Host 'Instalando Python 3.12 automáticamente para compilar Whisper compatible…' -ForegroundColor Cyan
        winget install --id Python.Python.3.12 --exact --source winget --silent --accept-package-agreements --accept-source-agreements
        if ($LASTEXITCODE -ne 0) { throw 'No pude instalar Python 3.12 automáticamente.' }
        $ProbePreference = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        & py -3.12 -c "import sys; assert sys.version_info[:2] == (3,12)" 2>$null
        $ErrorActionPreference = $ProbePreference
        if ($LASTEXITCODE -ne 0) { throw 'Python 3.12 se instaló pero el lanzador py no lo encuentra.' }
        $PreferredVersion = '3.12'
    }
    $PyArgs = @("-$PreferredVersion")
} else {
    $Python = Get-Command python -ErrorAction SilentlyContinue
    if (-not $Python) { throw 'No encuentro Python. Instala Python 3.10+ y activa Add Python to PATH.' }
    & python -c "import sys; assert sys.version_info >= (3,10), 'Sintia necesita Python 3.10 o superior'"
    if ($LASTEXITCODE -ne 0) { throw 'Instala Python 3.10 o superior.' }
    $Py = 'python'; $PyArgs = @()
}
if ($RegenerateOnly -and $WhisperFile) {
    $ExistingVenvPython = Join-Path $Root '.venv\Scripts\python.exe'
    if (-not (Test-Path $ExistingVenvPython)) { throw 'Primero ejecuta .\setup.ps1 --model tiny para instalar Sintia y su motor Whisper.' }
    & $ExistingVenvPython -c 'import pywhispercpp, numpy' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Falta pywhispercpp. Ejecuta .\setup.ps1 --model tiny para completar la instalación.' }
}

function Send-GuiEvent([hashtable]$Event) {
    if ($GuiWorker) {
        [Console]::Error.WriteLine('SINTIA_GUI_EVENT:' + ($Event | ConvertTo-Json -Compress))
    }
}
function Write-Step([string]$Message) {
    Send-GuiEvent @{ type = 'stage'; message = $Message }
    Write-Host "`n==> $Message" -ForegroundColor Cyan
}
function Invoke-WithSpinner([string]$Message, [scriptblock]$Action, [object[]]$ArgumentList = @()) {
    Send-GuiEvent @{ type = 'stage'; message = $Message }
    if ($GuiWorker) {
        & $Action @ArgumentList
        return
    }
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
    if ($GuiWorker) {
        & $Py @PyArgs (Join-Path $Root 'setup_download.py') --url $Url --destination $Destination
        if ($LASTEXITCODE -ne 0) { throw "Falló la descarga de $(Split-Path -Leaf $Destination)." }
        return
    }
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
function Test-WhisperModel([string]$Path) {
    if (-not (Test-Path $Path) -or (Get-Item $Path).Length -eq 0) { return $false }
    $Name = Split-Path -Leaf $Path
    if (-not $ModelSha256.ContainsKey($Name)) { throw "No hay SHA-256 oficial registrado para $Name." }
    $Actual = (Get-FileHash -Algorithm SHA256 -Path $Path).Hash.ToLowerInvariant()
    return $Actual -eq $ModelSha256[$Name]
}
function Ensure-WhisperModel([string]$Url, [string]$Path) {
    if (Test-WhisperModel $Path) { return }
    if (Test-Path $Path) {
        Write-Warning "El modelo existente no pasó la verificación SHA-256; se descargará de nuevo."
        Remove-Item -Force $Path
    }
    Invoke-Download $Url $Path
    if (-not (Test-WhisperModel $Path)) {
        Remove-Item -Force $Path -ErrorAction SilentlyContinue
        throw "La suma SHA-256 de $Path no coincide; el modelo está incompleto o alterado."
    }
}

if ($ModelSelected) {
    if ($WhisperFile) {
        $WhisperUrl = "https://huggingface.co/ggerganov/whisper.cpp/resolve/$WhisperRevision/$WhisperFile"
        $WhisperPath = Join-Path $ModelDir $WhisperFile
        Write-Step "Descargando/seleccionando modelo Whisper.cpp: $WhisperModel"
        Ensure-WhisperModel $WhisperUrl $WhisperPath
    }
    $ConfigDir = Join-Path $env:APPDATA 'Sintia'
    New-Item -ItemType Directory -Force -Path $ConfigDir | Out-Null
    $EnvFile = Join-Path $ConfigDir 'env'
    if (-not (Test-Path $EnvFile)) { New-Item -ItemType File -Path $EnvFile | Out-Null }
    if ($WhisperFile) {
        $Lines = @(Get-Content $EnvFile | ForEach-Object { $_ -replace "^\uFEFF", "" } | Where-Object { $_ -notmatch '^\s*SINTIA_WHISPER_MODEL=' })
        if ($PcProfile) {
            $Lines = @($Lines | Where-Object { $_ -notmatch '^\s*SINTIA_ASR_THREADS=' })
            $Lines += 'SINTIA_ASR_THREADS="4"'
        } elseif (-not ($Lines | Where-Object { $_ -match '^\s*SINTIA_ASR_THREADS=' })) {
            $Lines += 'SINTIA_ASR_THREADS="2"'
        }
        $Lines += ('SINTIA_WHISPER_MODEL="{0}"' -f $WhisperPath)
        Set-Content -Encoding UTF8 -Path $EnvFile -Value $Lines
        Write-Host "Whisper activado: $WhisperPath" -ForegroundColor Green
    } else {
        $Lines = @(Get-Content $EnvFile | ForEach-Object { $_ -replace "^\uFEFF", "" } | Where-Object { $_ -notmatch '^\s*SINTIA_WHISPER_MODEL=' })
        Set-Content -Encoding UTF8 -Path $EnvFile -Value $Lines
        Write-Host 'Whisper desactivado; Sintia usará Vosk.' -ForegroundColor Green
    }
}

if ($RegenerateOnly) {
    if ($WhisperFile) {
        Write-Host "Modelo cambiado a $WhisperModel. Reinicia Sintia para cargarlo." -ForegroundColor Green
    } else {
        Write-Host 'Whisper desactivado; Sintia usará Vosk. Reinicia Sintia.' -ForegroundColor Green
    }
    exit 0
}

$VenvPython = Join-Path $Root '.venv\Scripts\python.exe'
Write-Step 'Preparando entorno virtual'
if ((Test-Path $VenvPython) -and $PyArgs.Count -gt 0) {
    & $VenvPython -c "import sys; raise SystemExit(0 if sys.version_info[:2] == tuple(map(int, '$($PyArgs[0].TrimStart('-'))'.split('.'))) else 1)" 2>$null
    if ($LASTEXITCODE -ne 0) { $Recreate = $true }
}
if ($Recreate -and (Test-Path (Join-Path $Root '.venv'))) { Remove-Item -Recurse -Force (Join-Path $Root '.venv') }
if (-not (Test-Path $VenvPython)) {
    Invoke-WithSpinner 'Creando entorno virtual' { param($PythonCommand, $PythonArgs, $WorkingRoot) & $PythonCommand @PythonArgs -m venv (Join-Path $WorkingRoot '.venv'); if ($LASTEXITCODE -ne 0) { throw 'No pude crear el entorno virtual.' } } @($Py, $PyArgs, $Root)
}
Invoke-WithSpinner 'Actualizando pip' { param($PythonExe) & $PythonExe -m pip install --upgrade pip; if ($LASTEXITCODE -ne 0) { throw 'No pude actualizar pip.' } } @($VenvPython)
Invoke-WithSpinner 'Instalando dependencias Python' { param($PythonExe, $WorkingRoot) & $PythonExe -m pip install --retries 5 --timeout 30 -r (Join-Path $WorkingRoot 'requirements-windows.txt'); if ($LASTEXITCODE -ne 0) { throw 'Falló la instalación de dependencias Python.' } } @($VenvPython, $Root)
if ($CompileRequested) {
    Invoke-WithSpinner 'Instalando herramientas de compilación' { param($PythonExe, $WorkingRoot) & $PythonExe -m pip install --retries 5 --timeout 30 -r (Join-Path $WorkingRoot 'requirements-build.txt'); if ($LASTEXITCODE -ne 0) { throw 'No pude instalar PyInstaller.' } } @($VenvPython, $Root)
}

Write-Step 'Descargando el modelo Vosk (detección de activación y respaldo)'
$VoskName = 'vosk-model-small-es-0.42'
$VoskDir = Join-Path $Root $VoskName
$VoskZip = Join-Path $Root "downloads\$VoskName.zip"
if (-not (Test-Path (Join-Path $VoskDir 'am\final.mdl'))) {
    Invoke-Download "https://alphacephei.com/vosk/models/$VoskName.zip" $VoskZip
    Invoke-WithSpinner 'Extrayendo el modelo Vosk' { param($ArchivePath, $DestinationPath) Expand-Archive -Path $ArchivePath -DestinationPath $DestinationPath -Force } @($VoskZip, $Root)
    if (-not (Test-Path (Join-Path $VoskDir 'am\final.mdl'))) { throw 'El archivo descargado no contiene un modelo Vosk completo.' }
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
        if ($env:ANTHROPIC_API_KEY) {
            $ApiKey = $env:ANTHROPIC_API_KEY
            $Lines = @(Get-Content $EnvFile | ForEach-Object { if ($_ -match '^ANTHROPIC_API_KEY=') { "ANTHROPIC_API_KEY=$ApiKey" } else { $_ } })
            Set-Content -Encoding UTF8 -Path $EnvFile -Value $Lines
        } else {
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
}

if ($WhisperFile) {
    Write-Step 'Detectando GPU y preparando Vulkan automáticamente para Whisper'
    & $VenvPython (Join-Path $Root 'sintia_gpu_setup.py') --env-file $EnvFile
    if ($LASTEXITCODE -ne 0) {
        Write-Warning 'No pude preparar Vulkan; Whisper seguirá disponible en CPU.'
    }
    & icacls $EnvFile /inheritance:r /grant:r "$($env:USERNAME):(R,W)" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'No pude restaurar los permisos privados del archivo de configuración.' }
}

if ($PerformanceTest) {
    Write-Step 'Midiendo rendimiento de Whisper en este equipo'
    & $VenvPython (Join-Path $Root 'sintia_benchmark.py') --model $WhisperPath --env-file $EnvFile
    if ($LASTEXITCODE -ne 0) { throw 'La prueba de rendimiento falló; revisa el modelo y los recursos disponibles.' }
    & icacls $EnvFile /inheritance:r /grant:r "$($env:USERNAME):(R,W)" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'No pude restaurar los permisos privados del archivo de configuración.' }
}

$CompiledExecutable = ''
if ($CompileRequested) {
    Write-Step 'Compilando e instalando Sintia para Windows'
    & $VenvPython (Join-Path $Root 'setup_compile.py') --platform windows
    if ($LASTEXITCODE -ne 0) { throw 'Falló la compilación o instalación de Sintia.' }
    $LocalAppData = [Environment]::GetFolderPath('LocalApplicationData')
    $CompiledExecutable = Join-Path (Join-Path $LocalAppData 'Programs\Sintia') 'Sintia.exe'
    if (-not (Test-Path $CompiledExecutable)) { throw "No encuentro el ejecutable compilado: $CompiledExecutable" }
}

Write-Progress -Activity 'Instalando Sintia' -Completed
Write-Step 'Comprobación final'
try {
    Invoke-WithSpinner 'Ejecutando diagnóstico de Sintia' {
        param($PythonExe, $WorkingRoot)
        & $PythonExe (Join-Path $WorkingRoot 'sintia.py') --doctor
        if ($LASTEXITCODE -ne 0) { throw 'El diagnóstico encontró elementos por revisar.' }
    } @($VenvPython, $Root)
} catch {
    Write-Warning 'El diagnóstico encontró problemas. Revisa los mensajes anteriores y ejecuta .\.venv\Scripts\python.exe .\sintia.py --doctor cuando los hayas corregido.'
}
if ($ModelSelected -and $WhisperFile) {
    Write-Host "Modelo Whisper integrado y seleccionado: $WhisperPath" -ForegroundColor Green
    Write-Host 'El resultado de Vulkan se informa por separado arriba; si falló, la configuración queda en CPU.' -ForegroundColor Gray
    if ($PcProfile -and -not $PerformanceTest) { Write-Host 'Perfil PC activo: Large-v3 Turbo; Vosk ligero conserva la escucha continua.' -ForegroundColor Gray }
    if ($PerformanceTest) { Write-Host 'Perfil PC optimizado con la prueba de rendimiento.' -ForegroundColor Gray }
} elseif ($ModelSelected) {
    Write-Host 'Motor seleccionado: Vosk' -ForegroundColor Green
}
Write-Step 'Creando acceso directo en el menú Inicio'
try {
    $StartMenu = [Environment]::GetFolderPath('Programs')
    New-Item -ItemType Directory -Force -Path $StartMenu | Out-Null
    $ShortcutPath = Join-Path $StartMenu 'Sintia.lnk'
    $Shell = New-Object -ComObject WScript.Shell
    $Shortcut = $Shell.CreateShortcut($ShortcutPath)
    if ($CompiledExecutable) {
        $Shortcut.TargetPath = $CompiledExecutable
        $Shortcut.Arguments = ''
        $Shortcut.WorkingDirectory = Split-Path -Parent $CompiledExecutable
        $Shortcut.IconLocation = "$CompiledExecutable,0"
    } else {
        $ShortcutPython = Join-Path $Root '.venv\Scripts\pythonw.exe'
        if (-not (Test-Path $ShortcutPython)) { $ShortcutPython = $VenvPython }
        if (-not (Test-Path $VenvPython)) { throw "No encuentro el entorno virtual: $VenvPython" }
        $ShortcutScript = Join-Path $Root 'sintia.py'
        if (-not (Test-Path $ShortcutScript)) { throw "No encuentro el programa: $ShortcutScript" }
        $Shortcut.TargetPath = $ShortcutPython
        $Shortcut.Arguments = '"' + $ShortcutScript + '"'
        $Shortcut.WorkingDirectory = $Root
        $Shortcut.IconLocation = "$ShortcutPython,0"
    }
    $Shortcut.Description = 'Abrir Sintia'
    $Shortcut.Save()
    Write-Host "Acceso directo creado: $ShortcutPath" -ForegroundColor Green
} catch {
    Write-Warning "No pude crear el acceso directo: $($_.Exception.Message)"
}
if ($CompiledExecutable) {
    Write-Host "`nInstalación terminada. Ejecuta Sintia desde el menú Inicio o:`n  $CompiledExecutable" -ForegroundColor Green
} else {
    Write-Host "`nInstalación terminada. Para abrir Sintia:`n  .\.venv\Scripts\python.exe .\sintia.py" -ForegroundColor Green
}

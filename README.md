# Sintia

Asistente de voz de escritorio con Vosk, Whisper.cpp opcional, Piper y Claude.

## Requisitos

- Python 3.10 o superior.
- Micrófono y salida de audio funcionales.
- Una clave de API de Anthropic para generar respuestas.
- Conexión a Internet durante la instalación para descargar dependencias y modelos.

## Instalación en Linux

En Debian/Ubuntu, Fedora, Arch Linux y openSUSE:

```bash
chmod +x setup.sh
./setup.sh
```

El instalador crea `venv/`, instala las dependencias, descarga el modelo español de Vosk y la voz Piper, y crea la configuración local. Si seleccionas Whisper, también descarga el modelo elegido y lo activa en Sintia. En distribuciones no reconocidas, instala Python, Tk, PortAudio y espeak-ng manualmente antes de ejecutar el script.

Para instalar o cambiar el modelo de reconocimiento:

```bash
./setup.sh --model tiny       # instalar y activar Tiny Q5_1
./setup.sh --regenerate base  # cambiar a Base Q5_1
./setup.sh --regenerate small # probar Small Q5_1
./setup.sh --model vosk       # desactivar Whisper y usar Vosk
./setup.sh --list-models      # ver opciones y modelos descargados
```

`--modelo` y `--regenerar-modelo` son alias en español. `--regenerate` está pensado para las siguientes pruebas: solo descarga/activa el modelo y actualiza la configuración, sin reinstalar dependencias ni volver a descargar Vosk. Reutiliza el archivo si ya está descargado. Primero realiza la instalación normal con `--model` (o sin argumentos). Para una Raspberry Pi 4 de 2 GB empieza por `tiny`; en una de 8 GB puedes probar `base`. `small` es experimental y puede tardar mucho por la CPU de la Pi.

Vosk sigue funcionando en segundo plano para detectar la palabra de activación y mantener el mecanismo de escucha/interrupción. Whisper.cpp procesa la frase completa al terminar de hablar. Si Whisper no carga o falla durante una transcripción, Sintia vuelve a utilizar el texto de Vosk. La primera carga de Whisper consume memoria adicional y la transcripción puede tardar varios segundos, según el modelo y la Raspberry Pi.

Para iniciar:

```bash
./venv/bin/python sintia.py
```

## Instalación en Windows 10/11

Instala Python 3.10+ desde [python.org](https://www.python.org/downloads/) y marca **Add Python to PATH**. Asegúrate de incluir Tcl/Tk en el instalador de Python.

Abre PowerShell en la carpeta de Sintia y ejecuta:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\setup.ps1
```

Para seleccionar o cambiar el reconocimiento, usa los mismos argumentos:

```powershell
.\setup.ps1 --model tiny
.\setup.ps1 --regenerate base
.\setup.ps1 --model vosk
.\setup.ps1 --list-models
```

Para iniciar:

```powershell
.\.venv\Scripts\python.exe .\sintia.py
```

## Configuración

La clave `ANTHROPIC_API_KEY` se guarda fuera del repositorio:

- Linux: `${XDG_CONFIG_HOME:-~/.config}/sintia/env`
- Windows: `%APPDATA%\Sintia\env`

El historial también se guarda en el directorio de datos del usuario, no dentro del repositorio.

Variables opcionales:

- `SINTIA_MODEL`: modelo de Claude.
- `SINTIA_MIC`: número o fragmento del nombre del micrófono.
- `SINTIA_SPEAKER`: número o fragmento del nombre de la salida.
- `SINTIA_SPEED`: velocidad de Piper.
- `SINTIA_FOLLOWUP`: segundos de seguimiento sin repetir la palabra de activación.
- `SINTIA_BARGE_THRESHOLD`: sensibilidad de la interrupción por voz (valor inicial `0.028`; menor = más sensible).
- `SINTIA_WHISPER_MODEL`: ruta al modelo Whisper.cpp seleccionado por el instalador.
- `SINTIA_ASR_THREADS`: hilos de CPU para Whisper (por defecto 2; en Raspberry Pi conviene mantenerlo bajo).
- `SINTIA_REMEMBER=0`: desactiva el historial persistente.

## Interrupciones por voz

Mientras Sintia piensa o habla, el micrófono sigue capturando audio. Si detecta voz por encima del umbral durante varios bloques, detiene la respuesta, conserva el audio de la interrupción y lo transcribe como el siguiente turno. La detección por energía no sustituye a un cancelador acústico de eco; para evitar que el sonido de los altavoces se confunda con la voz del usuario, se recomienda usar auriculares o ajustar `SINTIA_BARGE_THRESHOLD`.

## Diagnóstico

Linux:

```bash
./venv/bin/python sintia.py --doctor
./venv/bin/python sintia.py --ping
```

Windows:

```powershell
.\.venv\Scripts\python.exe .\sintia.py --doctor
.\.venv\Scripts\python.exe .\sintia.py --ping
```

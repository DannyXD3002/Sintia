#!/usr/bin/env bash
# Instalador de Sintia para Linux.
# Administra dependencias, Vosk, Piper y modelos Whisper.cpp.
# Si se selecciona Whisper, Sintia lo usa para la transcripción final y conserva Vosk
# para detección de actividad/activación y como respaldo.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"
ORIGINAL_ARGS=("$@")

RECREATE=0 CACHE=0 OFFLINE=0 APT=1 VOICE=1 SKIP_API_KEY=0
WHISPER_MODEL="" LIST_MODELS=0 MODEL_SELECTED=0 REGENERATE_ONLY=0
PC_PROFILE=0
PERFORMANCE_TEST=0
COMPILE=0 COMPILE_PLATFORM=""
GUI_WORKER=0 NO_GUI=0

usage() {
  cat <<'HELP'
Uso:
  ./setup.sh                              instalación normal
  ./setup.sh --model tiny                 instalar y activar Tiny Q5_1
  ./setup.sh --pc                         perfil PC: Whisper Large-v3 Turbo Q5_0
  ./setup.sh --pc -p                      medir CPU/RAM/GPU y ajustar Whisper
  ./setup.sh --compile                    instalar la app compilada para esta distro Linux
  ./setup.sh --compile-linux --pc -p      compilar Linux y calibrar Whisper
  ./setup.sh --modelo base                alias en español
  ./setup.sh --regenerate base            cambiar/activar otro modelo
  ./setup.sh --regenerar-modelo small     alias en español (solo cambia modelo)
  ./setup.sh --model vosk                 desactivar Whisper y usar solo Vosk
  ./setup.sh --list-models                mostrar modelos disponibles y descargados
  ./setup.sh --recreate                   reconstruir el entorno virtual
  ./setup.sh --cache-wheels               guardar ruedas Python en ./wheels
  ./setup.sh --offline                    instalar desde cachés locales
  ./setup.sh --no-apt                     no instalar paquetes del sistema
  ./setup.sh --no-voice                   no descargar la voz Piper
  ./setup.sh --skip-api-key               no solicitar la clave API
  ./setup.sh --no-gui                     usar el instalador de terminal

Modelos Whisper multilingües:
  tiny / tiny-q5_1       menor consumo; buena primera prueba en Pi 4 de 2 GB
  base / base-q5_1       más preciso; probar en Pi 4 de 8 GB
  small / small-q5_1     experimental; exige bastante más CPU y RAM
  large-v3-turbo / turbo Q5_0; ~550 MB, requiere más CPU y memoria
  vosk                   desactivar Whisper y volver al reconocimiento Vosk

Los alias tiny, base y small seleccionan su variante cuantizada Q5_1.
Los modelos se conservan en ./models/whisper. --regenerate solo cambia el modelo y no reinstala el resto.
HELP
}

while (($#)); do
  case "$1" in
    --recreate) RECREATE=1; shift ;;
    --cache-wheels) CACHE=1; shift ;;
    --offline) OFFLINE=1; shift ;;
    --no-apt) APT=0; shift ;;
    --no-voice) VOICE=0; shift ;;
    --skip-api-key) SKIP_API_KEY=1; shift ;;
    --gui-worker) GUI_WORKER=1; shift ;;
    --no-gui) NO_GUI=1; shift ;;
    --model|--modelo)
      [[ $# -ge 2 ]] || { echo "Falta el nombre del modelo después de $1" >&2; exit 2; }
      WHISPER_MODEL="$2"; MODEL_SELECTED=1; shift 2 ;;
    --regenerate|--regenerate-model|--regenerar-modelo)
      [[ $# -ge 2 ]] || { echo "Falta el nombre del modelo después de $1" >&2; exit 2; }
      WHISPER_MODEL="$2"; MODEL_SELECTED=1; REGENERATE_ONLY=1; shift 2 ;;
    --pc) PC_PROFILE=1; shift ;;
    --compile) COMPILE=1; COMPILE_PLATFORM=linux; shift ;;
    --compile-linux) COMPILE=1; COMPILE_PLATFORM=linux; shift ;;
    --compile-windows)
      echo "Este instalador solo compila para Linux. Para Windows, ejecuta setup.ps1 --compile-windows." >&2
      exit 2 ;;
    -p|--performance|--benchmark) PERFORMANCE_TEST=1; shift ;;
    --list-models) LIST_MODELS=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Opción desconocida: $1" >&2; usage >&2; exit 1 ;;
  esac
done

if [[ $COMPILE == 1 && $COMPILE_PLATFORM != linux ]]; then
  echo "Este instalador solo compila para Linux." >&2
  exit 2
fi
if [[ $COMPILE == 1 && ( $REGENERATE_ONLY == 1 || $LIST_MODELS == 1 ) ]]; then
  echo "--compile no se combina con --regenerate ni --list-models." >&2
  exit 2
fi

MODEL_DIR="$DIR/models/whisper"
WHISPER_REVISION="5359861c739e955e79d9a303bcbc70fb988958b1"
MODEL_NAME=""
MODEL_URL=""
resolve_model() {
  local requested="${1,,}"
  case "$requested" in
    vosk|off|none) MODEL_NAME=""; MODEL_URL=""; return 0 ;;
    tiny|tiny-q5_1) MODEL_NAME="ggml-tiny-q5_1.bin"; MODEL_SHA256="818710568da3ca15689e31a743197b520007872ff9576237bda97bd1b469c3d7" ;;
    base|base-q5_1) MODEL_NAME="ggml-base-q5_1.bin"; MODEL_SHA256="422f1ae452ade6f30a004d7e5c6a43195e4433bc370bf23fac9cc591f01a8898" ;;
    small|small-q5_1) MODEL_NAME="ggml-small-q5_1.bin"; MODEL_SHA256="ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb" ;;
    large-v3-turbo|turbo) MODEL_NAME="ggml-large-v3-turbo-q5_0.bin"; MODEL_SHA256="394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2" ;;
    tiny-full|tiny-fp16) MODEL_NAME="ggml-tiny.bin"; MODEL_SHA256="be07e048e1e599ad46341c8d2a135645097a538221678b7acdd1b1919c6e1b21" ;;
    base-full|base-fp16) MODEL_NAME="ggml-base.bin"; MODEL_SHA256="60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe" ;;
    small-full|small-fp16) MODEL_NAME="ggml-small.bin"; MODEL_SHA256="1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b" ;;
    *) echo "Modelo no reconocido: $1" >&2; echo "Usa --list-models para ver opciones." >&2; exit 2 ;;
  esac
  MODEL_URL="https://huggingface.co/ggerganov/whisper.cpp/resolve/$WHISPER_REVISION/$MODEL_NAME"
}
MODEL_SHA256=""

if [[ $PC_PROFILE == 1 ]]; then
  if [[ $MODEL_SELECTED == 1 || $LIST_MODELS == 1 ]]; then
    echo "--pc no se combina con --model, --regenerate ni --list-models." >&2
    exit 2
  fi
  WHISPER_MODEL="large-v3-turbo"
  MODEL_SELECTED=1
fi
if [[ $PERFORMANCE_TEST == 1 && $PC_PROFILE != 1 ]]; then
  echo "-p requiere --pc." >&2
  exit 2
fi

# Validar el nombre antes de instalar paquetes o descargar dependencias.
if [[ $MODEL_SELECTED == 1 ]]; then resolve_model "$WHISPER_MODEL"; fi
if [[ $PERFORMANCE_TEST == 1 && -z "$MODEL_NAME" ]]; then
  echo "-p requiere un modelo Whisper; el perfil --pc ya lo selecciona." >&2
  exit 2
fi
if [[ $REGENERATE_ONLY == 1 && -n "$MODEL_NAME" ]]; then
  [[ -x venv/bin/python ]] || { echo "Primero ejecuta ./setup.sh --model tiny para instalar Sintia y su motor Whisper." >&2; exit 1; }
  venv/bin/python -c 'import pywhispercpp, numpy' >/dev/null 2>&1 || { echo "Falta pywhispercpp. Ejecuta ./setup.sh --model tiny para completar la instalación." >&2; exit 1; }
fi

if [[ $LIST_MODELS == 1 ]]; then
  echo "Modelos disponibles (multilingües):"
  printf '  %-18s %s\n' tiny 'Q5_1, ~32 MB (Pi 2 GB)' base 'Q5_1, ~60 MB (Pi 8 GB)' small 'Q5_1, ~181 MB (experimental)' large-v3-turbo 'Q5_0, ~550 MB (PC; más preciso y exigente)' vosk 'desactivar Whisper' tiny-full 'sin cuantizar' base-full 'sin cuantizar' small-full 'sin cuantizar'
  printf "\nModelos descargados:\n"
  if compgen -G "$MODEL_DIR/*.bin" >/dev/null; then
    find "$MODEL_DIR" -maxdepth 1 -type f -name '*.bin' -printf '  %f (%s bytes)\n' | sort
  else
    echo "  (ninguno)"
  fi
  exit 0
fi

if [[ $GUI_WORKER == 0 && $NO_GUI == 0 ]]; then
  if ! python3 -c 'import tkinter' >/dev/null 2>&1 && [[ $APT == 1 && $OFFLINE == 0 ]]; then
    BOOTSTRAP_SUDO=()
    if [[ $(id -u) -ne 0 ]]; then BOOTSTRAP_SUDO=(sudo); fi
    if command -v apt-get >/dev/null; then
      if ! ("${BOOTSTRAP_SUDO[@]}" apt-get update && "${BOOTSTRAP_SUDO[@]}" apt-get install -y python3-tk); then
        printf '\033[33m!  No pude instalar Tkinter automáticamente.\033[0m\n' >&2
      fi
    elif command -v dnf >/dev/null; then
      if ! "${BOOTSTRAP_SUDO[@]}" dnf install -y python3-tkinter; then printf '\033[33m!  No pude instalar Tkinter automáticamente.\033[0m\n' >&2; fi
    elif command -v pacman >/dev/null; then
      if ! "${BOOTSTRAP_SUDO[@]}" pacman -S --needed --noconfirm tk; then printf '\033[33m!  No pude instalar Tkinter automáticamente.\033[0m\n' >&2; fi
    elif command -v zypper >/dev/null; then
      if ! "${BOOTSTRAP_SUDO[@]}" zypper --non-interactive install python3-tk; then printf '\033[33m!  No pude instalar Tkinter automáticamente.\033[0m\n' >&2; fi
    fi
  fi
  if python3 -c 'import tkinter' >/dev/null 2>&1; then
    GUI_ARGS=()
    for arg in "${ORIGINAL_ARGS[@]}"; do
      [[ $arg == --gui-worker || $arg == --no-gui ]] || GUI_ARGS+=("$arg")
    done
    python3 "$DIR/setup_gui.py" --root "$DIR" --platform linux -- "${GUI_ARGS[@]}"
    exit $?
  fi
  printf '\033[33m!  Tkinter no está disponible; continuaré en terminal. Instala python3-tk para habilitar la interfaz.\033[0m\n' >&2
fi

VOSK_NAME="vosk-model-small-es-0.42"
VOSK_URL="https://alphacephei.com/vosk/models/${VOSK_NAME}.zip"
VOICE_NAME="${SINTIA_VOICE:-es_MX-claude-high}"
CONF_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/sintia"
ENV_FILE="$CONF_DIR/env"

gui_event() {
  [[ $GUI_WORKER == 1 ]] || return 0
  local payload
  payload="$(python3 -c 'import json,sys; print(json.dumps({"type":sys.argv[1],"message":sys.argv[2]},ensure_ascii=False))' "$1" "$2")"
  printf 'SINTIA_GUI_EVENT:%s\n' "$payload" >&2
}
say()  { gui_event stage "$*"; printf '\n\033[1m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[33m!  %s\033[0m\n' "$*"; }
# Ejecuta tareas largas con un indicador animado. El registro se muestra si falla.
run_with_spinner() {
  local message="$1"; shift
  gui_event stage "$message"
  if [[ $GUI_WORKER == 1 ]]; then
    "$@"
    return $?
  fi
  local log; log="$(mktemp)"
  local pid status
  printf '%s ' "$message"
  "$@" >"$log" 2>&1 & pid=$!
  local frames='|/-\\' i=0
  while kill -0 "$pid" 2>/dev/null; do
    printf '\r%s %s' "$message" "${frames:i++%4:1}"
    sleep 0.12
  done
  if wait "$pid"; then
    printf '\r%s [OK]\n' "$message"
    [[ ! -s "$log" ]] || tail -n 6 "$log"
    rm -f "$log"
  else
    status=$?
    printf '\r%s [ERROR]\n' "$message"
    cat "$log" >&2
    rm -f "$log"
    return "$status"
  fi
}
fetch() {
  local url="$1" dest="$2"
  mkdir -p "$(dirname "$dest")"
  if [[ -s "$dest" ]]; then return 0; fi
  if [[ $GUI_WORKER == 1 ]]; then
    python3 setup_download.py --url "$url" --destination "$dest"
    return $?
  fi
  # curl presenta porcentaje, velocidad y bytes restantes en terminales interactivos.
  curl --progress-bar -fL --retry 8 --retry-delay 3 --retry-all-errors -C - -o "$dest.part" "$url" && mv "$dest.part" "$dest"
}
verify_whisper_model() {
  local file="$1" expected="$2" actual
  command -v sha256sum >/dev/null 2>&1 || { echo "Falta sha256sum; instala coreutils para verificar el modelo." >&2; return 1; }
  actual="$(sha256sum "$file" | awk '{print $1}')" || return 1
  [[ "$actual" == "$expected" ]] || { echo "La suma SHA-256 de $file no coincide; el modelo está incompleto o alterado." >&2; return 1; }
}
ensure_whisper_model() {
  local file="$1" url="$2" expected="$3"
  if [[ -s "$file" ]] && verify_whisper_model "$file" "$expected"; then return 0; fi
  if [[ -e "$file" ]]; then
    [[ $OFFLINE == 0 ]] || { echo "El modelo $file no pasó la verificación y no hay conexión para descargarlo de nuevo." >&2; return 1; }
    warn "El modelo existente no pasó la verificación; se descargará de nuevo."
    rm -f "$file"
  fi
  [[ $OFFLINE == 0 ]] || { echo "Modo offline: falta un modelo válido en $file"; return 1; }
  fetch "$url" "$file" || { rm -f "$file.part"; echo "Falló la descarga de $file"; return 1; }
  verify_whisper_model "$file" "$expected" || { rm -f "$file"; return 1; }
}

# --regenerate cambia únicamente el modelo: no reinstala dependencias ni Vosk.
if [[ $REGENERATE_ONLY == 1 ]]; then
  if [[ -n "$MODEL_NAME" ]]; then
    mkdir -p "$MODEL_DIR"
    ensure_whisper_model "$MODEL_DIR/$MODEL_NAME" "$MODEL_URL" "$MODEL_SHA256"
  fi
  mkdir -p "$CONF_DIR"; chmod 700 "$CONF_DIR"; touch "$ENV_FILE"; chmod 600 "$ENV_FILE"
  if [[ -n "$MODEL_NAME" ]]; then
    tmp="$(mktemp)"; grep -v -E '^SINTIA_WHISPER_MODEL=' "$ENV_FILE" > "$tmp" || true
    if ! grep -q -E '^SINTIA_ASR_THREADS=' "$tmp"; then printf 'SINTIA_ASR_THREADS="2"\n' >> "$tmp"; fi
    printf 'SINTIA_WHISPER_MODEL="%s"\n' "$MODEL_DIR/$MODEL_NAME" >> "$tmp"
    cat "$tmp" > "$ENV_FILE"; rm -f "$tmp"
    echo "Modelo cambiado a $WHISPER_MODEL. Reinicia Sintia para cargarlo."
  else
    tmp="$(mktemp)"; grep -v -E '^SINTIA_WHISPER_MODEL=' "$ENV_FILE" > "$tmp" || true
    cat "$tmp" > "$ENV_FILE"; rm -f "$tmp"
    echo "Whisper desactivado; Sintia usará Vosk. Reinicia Sintia."
  fi
  exit 0
fi

# ---- 1. Paquetes del sistema
if [[ $APT == 1 && $OFFLINE == 0 ]]; then
  SUDO=""; [[ $(id -u) -ne 0 ]] && SUDO="sudo"
  if command -v apt-get >/dev/null; then
    say "Paquetes del sistema (APT)"
    PKGS=(python3 python3-pip python3-venv python3-tk libportaudio2 libasound2-plugins pulseaudio-utils alsa-utils espeak-ng curl unzip build-essential cmake)
    missing=(); for p in "${PKGS[@]}"; do dpkg -s "$p" >/dev/null 2>&1 || missing+=("$p"); done
    if ((${#missing[@]})); then
      if [[ -n "$SUDO" ]]; then sudo -v; fi
      run_with_spinner "Actualizando índices APT" $SUDO apt-get update
      run_with_spinner "Instalando paquetes del sistema" $SUDO apt-get install -y "${missing[@]}"
    else echo "Ya están todos."; fi
  elif command -v dnf >/dev/null; then
    say "Paquetes del sistema (DNF)"; [[ -z "$SUDO" ]] || sudo -v
    run_with_spinner "Instalando paquetes del sistema (DNF)" $SUDO dnf install -y python3 python3-pip python3-tkinter portaudio portaudio-devel alsa-lib espeak-ng curl unzip gcc-c++ cmake
  elif command -v pacman >/dev/null; then
    say "Paquetes del sistema (Pacman)"; [[ -z "$SUDO" ]] || sudo -v
    run_with_spinner "Instalando paquetes del sistema (Pacman)" $SUDO pacman -S --needed --noconfirm python python-pip tk portaudio alsa-lib espeak-ng curl unzip base-devel cmake
  elif command -v zypper >/dev/null; then
    say "Paquetes del sistema (Zypper)"; [[ -z "$SUDO" ]] || sudo -v
    run_with_spinner "Instalando paquetes del sistema (Zypper)" $SUDO zypper --non-interactive install python3 python3-pip python3-tk portaudio portaudio-devel alsa espeak-ng curl unzip gcc-c++ cmake
  else
    warn "No reconozco el gestor de paquetes. Instala Python 3.10+, Tk, PortAudio y espeak-ng manualmente."
  fi
fi

# ---- 2. Entorno virtual
say "Entorno virtual"
if [[ $RECREATE == 1 ]] || ! venv/bin/python -c 'import sys' >/dev/null 2>&1; then
  rm -rf venv; run_with_spinner "Creando entorno virtual" python3 -m venv venv; echo "venv creado con $(venv/bin/python --version)"
else echo "venv existente: $(venv/bin/python --version)"; fi
PIP=(venv/bin/python -m pip --disable-pip-version-check)
REQUIREMENTS=(-r requirements.txt)
if [[ $COMPILE == 1 ]]; then REQUIREMENTS+=(-r requirements-build.txt); fi
if [[ $OFFLINE == 1 ]]; then
  [[ -d wheels ]] || { echo "No existe ./wheels (créalo antes con --cache-wheels)"; exit 1; }
  run_with_spinner "Instalando dependencias Python (modo offline)" "${PIP[@]}" install --no-index --find-links wheels "${REQUIREMENTS[@]}"
else
  run_with_spinner "Instalando dependencias Python" "${PIP[@]}" install --retries 10 --timeout 30 "${REQUIREMENTS[@]}"
  if [[ $CACHE == 1 ]]; then say "Guardando paquetes en ./wheels"; run_with_spinner "Descargando paquetes para caché" "${PIP[@]}" download --retries 10 --timeout 30 "${REQUIREMENTS[@]}" -d wheels; fi
fi

# ---- 3. Modelo Vosk, detector de activación y respaldo de transcripción
say "Modelo Vosk"
if [[ -s "$VOSK_NAME/am/final.mdl" ]]; then echo "Ya está: $VOSK_NAME"
else
  rm -rf "$VOSK_NAME"
  if [[ ! -f "downloads/$VOSK_NAME.zip" ]]; then
    [[ $OFFLINE == 1 ]] && { echo "Sin internet y falta downloads/$VOSK_NAME.zip"; exit 1; }
    fetch "$VOSK_URL" "downloads/$VOSK_NAME.zip" || { echo "No pude descargar Vosk desde $VOSK_URL"; exit 1; }
  fi
  run_with_spinner "Extrayendo el modelo Vosk" unzip -q "downloads/$VOSK_NAME.zip" -d .
  [[ -s "$VOSK_NAME/am/final.mdl" ]] || { echo "El archivo descargado no contiene un modelo Vosk completo." >&2; exit 1; }
  echo "Listo: $VOSK_NAME"
fi

# ---- 4. Motor/modelo Whisper.cpp (opcional, integrado en sintia.py)
if [[ $MODEL_SELECTED == 1 ]]; then
  if [[ -n "$MODEL_NAME" ]]; then
    say "Modelo Whisper.cpp: $WHISPER_MODEL"
    mkdir -p "$MODEL_DIR"
    ensure_whisper_model "$MODEL_DIR/$MODEL_NAME" "$MODEL_URL" "$MODEL_SHA256"
  fi
  mkdir -p "$CONF_DIR"; touch "$ENV_FILE"
  if [[ -n "$MODEL_NAME" ]]; then
    tmp="$(mktemp)"
    grep -v -E '^SINTIA_WHISPER_MODEL=' "$ENV_FILE" > "$tmp" || true
    if [[ $PC_PROFILE == 1 ]]; then
      grep -v -E '^SINTIA_ASR_THREADS=' "$tmp" > "$tmp.pc" || true
      mv "$tmp.pc" "$tmp"
      printf 'SINTIA_ASR_THREADS="4"\n' >> "$tmp"
    elif ! grep -q -E '^SINTIA_ASR_THREADS=' "$tmp"; then
      printf 'SINTIA_ASR_THREADS="2"\n' >> "$tmp"
    fi
    printf 'SINTIA_WHISPER_MODEL="%s"\n' "$MODEL_DIR/$MODEL_NAME" >> "$tmp"
    cat "$tmp" > "$ENV_FILE"; rm -f "$tmp"
    echo "Whisper activado: $MODEL_DIR/$MODEL_NAME"
  else
    tmp="$(mktemp)"
    grep -v -E '^SINTIA_WHISPER_MODEL=' "$ENV_FILE" > "$tmp" || true
    cat "$tmp" > "$ENV_FILE"; rm -f "$tmp"
    echo "Whisper desactivado; Sintia usará Vosk."
  fi
fi

# ---- 5. Voz Piper
if [[ $VOICE == 1 ]]; then
  say "Voz Piper ($VOICE_NAME)"
  region="${VOICE_NAME%%-*}"; rest="${VOICE_NAME#*-}"; family="${region%%_*}"; voice="${rest%-*}"; quality="${rest##*-}"
  base="https://huggingface.co/rhasspy/piper-voices/resolve/main/$family/$region/$voice/$quality/$VOICE_NAME"
  if [[ -f "voices/$VOICE_NAME.onnx" && -f "voices/$VOICE_NAME.onnx.json" ]]; then echo "Ya está."
  elif [[ $OFFLINE == 1 ]]; then warn "Sin internet: me quedo con espeak-ng"
  elif ! { fetch "$base.onnx" "voices/$VOICE_NAME.onnx" && fetch "$base.onnx.json" "voices/$VOICE_NAME.onnx.json"; }; then warn "No pude bajar la voz; Sintia usará espeak-ng."; fi
fi

# ---- 6. Configuración
say "Configuración"
mkdir -p "$CONF_DIR"; chmod 700 "$CONF_DIR"
if [[ ! -f "$ENV_FILE" ]]; then
  (umask 077; cat > "$ENV_FILE" <<'EOT'
# Configuración de Sintia. No subas este archivo a ningún repositorio.
ANTHROPIC_API_KEY=
#SINTIA_MODEL=claude-haiku-5-5
#SINTIA_MIC=
#SINTIA_FOLLOWUP=6
#SINTIA_SPEED=1.0
#SINTIA_REMEMBER=1
#SINTIA_WAKE_EXTRA=
#SINTIA_BARGE_THRESHOLD=0.028
#SINTIA_DEBUG=1
# SINTIA_WHISPER_MODEL=/ruta/al/modelo/ggml-tiny-q5_1.bin
EOT
  )
fi
if ! grep -q '^ANTHROPIC_API_KEY=' "$ENV_FILE"; then printf '\nANTHROPIC_API_KEY=\n' >> "$ENV_FILE"; fi
chmod 600 "$ENV_FILE"
if ! grep -Eq '^ANTHROPIC_API_KEY=.+' "$ENV_FILE"; then
  key="${ANTHROPIC_API_KEY:-}"
  if [[ -z "$key" && $SKIP_API_KEY == 0 && -t 0 ]]; then
    read -rsp "Pega tu ANTHROPIC_API_KEY (no se verá; Enter para saltar): " key; echo
  fi
  if [[ -n "$key" ]]; then
    tmp="$(umask 077; mktemp)"
    grep -v '^ANTHROPIC_API_KEY=' "$ENV_FILE" > "$tmp" || true
    printf 'ANTHROPIC_API_KEY=%s\n' "$key" >> "$tmp"
    cat "$tmp" > "$ENV_FILE"; rm -f "$tmp"
  fi
fi

if [[ -n "$MODEL_NAME" ]]; then
  GPU_SETUP_ARGS=(--env-file "$ENV_FILE")
  [[ $OFFLINE == 0 ]] || GPU_SETUP_ARGS+=(--offline)
  [[ $APT == 1 ]] || GPU_SETUP_ARGS+=(--no-system-packages)
  say "Detectando GPU y preparando Vulkan automáticamente para Whisper"
  if ! venv/bin/python sintia_gpu_setup.py "${GPU_SETUP_ARGS[@]}"; then
    warn "No pude preparar Vulkan; Whisper seguirá disponible en CPU."
  fi
  chmod 600 "$ENV_FILE"
fi

if [[ $PERFORMANCE_TEST == 1 ]]; then
  say "Midiendo rendimiento de Whisper en este equipo"
  venv/bin/python sintia_benchmark.py --model "$MODEL_DIR/$MODEL_NAME" --env-file "$ENV_FILE" || {
    echo "La prueba de rendimiento falló; revisa el modelo y los recursos disponibles." >&2
    exit 1
  }
fi

# ---- 7. Acceso directo
COMPILED_EXECUTABLE=""
if [[ $COMPILE == 1 ]]; then
  say "Compilando e instalando Sintia para Linux"
  run_with_spinner "Compilando e instalando Sintia" venv/bin/python setup_compile.py --platform linux
  COMPILED_EXECUTABLE="$HOME/.local/opt/sintia/Sintia"
  [[ -x "$COMPILED_EXECUTABLE" ]] || { echo "No encuentro el ejecutable compilado: $COMPILED_EXECUTABLE" >&2; exit 1; }
fi
mkdir -p "$HOME/.local/share/applications"
if [[ $COMPILE == 1 ]]; then
  APP_EXEC="$COMPILED_EXECUTABLE"
  APP_WORKDIR="$(dirname "$COMPILED_EXECUTABLE")"
  cat > "$HOME/.local/share/applications/sintia.desktop" <<EOT
[Desktop Entry]
Type=Application
Name=Sintia
Comment=Asistente de voz
Exec="$APP_EXEC"
Path=$APP_WORKDIR
Icon=audio-input-microphone
Terminal=false
Categories=Utility;
EOT
else
  cat > "$HOME/.local/share/applications/sintia.desktop" <<EOT
[Desktop Entry]
Type=Application
Name=Sintia
Comment=Asistente de voz
Exec="$DIR/venv/bin/python" "$DIR/sintia.py"
Path=$DIR
Icon=audio-input-microphone
Terminal=false
Categories=Utility;
EOT
fi

# ---- 8. Diagnóstico
say "Diagnóstico"
if [[ $COMPILE == 1 ]]; then
  if ! run_with_spinner "Ejecutando diagnóstico de Sintia" "$COMPILED_EXECUTABLE" --doctor; then
    warn "El diagnóstico encontró problemas. Revisa los mensajes anteriores y ejecuta $COMPILED_EXECUTABLE --doctor cuando los hayas corregido."
  fi
elif ! run_with_spinner "Ejecutando diagnóstico de Sintia" venv/bin/python sintia.py --doctor; then
  warn "El diagnóstico encontró problemas. Revisa los mensajes anteriores y ejecuta ./venv/bin/python sintia.py --doctor cuando los hayas corregido."
fi
echo
if [[ $MODEL_SELECTED == 1 && -n "$MODEL_NAME" ]]; then
  echo "Whisper integrado y seleccionado: $MODEL_DIR/$MODEL_NAME"
  if [[ $PC_PROFILE == 1 && $PERFORMANCE_TEST == 0 ]]; then
    echo "Perfil PC activo: Large-v3 Turbo; Vosk ligero conserva la escucha continua."
  fi
  [[ $PERFORMANCE_TEST == 0 ]] || echo "Perfil PC optimizado con la prueba de rendimiento."
elif [[ $MODEL_SELECTED == 1 ]]; then
  echo "Motor seleccionado: Vosk"
fi
if [[ $COMPILE == 1 ]]; then
  echo "Instalación compilada terminada. Ejecuta Sintia desde el menú de aplicaciones o: $COMPILED_EXECUTABLE"
else
  echo "Para abrirla: $DIR/venv/bin/python $DIR/sintia.py (o desde el menú: Sintia)"
fi

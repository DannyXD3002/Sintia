#!/usr/bin/env bash
# Instalador de Sintia para Linux.
# Administra dependencias, Vosk, Piper y modelos Whisper.cpp.
# Si se selecciona Whisper, Sintia lo usa para la transcripción final y conserva Vosk
# para detección de actividad/activación y como respaldo.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

RECREATE=0 CACHE=0 OFFLINE=0 APT=1 VOICE=1
WHISPER_MODEL="" LIST_MODELS=0 MODEL_SELECTED=0 REGENERATE_ONLY=0

usage() {
  cat <<'HELP'
Uso:
  ./setup.sh                              instalación normal
  ./setup.sh --model tiny                 instalar y activar Tiny Q5_1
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

Modelos Whisper multilingües:
  tiny / tiny-q5_1       menor consumo; buena primera prueba en Pi 4 de 2 GB
  base / base-q5_1       más preciso; probar en Pi 4 de 8 GB
  small / small-q5_1     experimental; exige bastante más CPU y RAM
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
    --model|--modelo)
      [[ $# -ge 2 ]] || { echo "Falta el nombre del modelo después de $1" >&2; exit 2; }
      WHISPER_MODEL="$2"; MODEL_SELECTED=1; shift 2 ;;
    --regenerate|--regenerate-model|--regenerar-modelo)
      [[ $# -ge 2 ]] || { echo "Falta el nombre del modelo después de $1" >&2; exit 2; }
      WHISPER_MODEL="$2"; MODEL_SELECTED=1; REGENERATE_ONLY=1; shift 2 ;;
    --list-models) LIST_MODELS=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Opción desconocida: $1" >&2; usage >&2; exit 1 ;;
  esac
done

MODEL_DIR="$DIR/models/whisper"
MODEL_NAME=""
MODEL_URL=""
resolve_model() {
  local requested="${1,,}"
  case "$requested" in
    vosk|off|none) MODEL_NAME=""; MODEL_URL=""; return 0 ;;
    tiny|tiny-q5_1) MODEL_NAME="ggml-tiny-q5_1.bin" ;;
    base|base-q5_1) MODEL_NAME="ggml-base-q5_1.bin" ;;
    small|small-q5_1) MODEL_NAME="ggml-small-q5_1.bin" ;;
    tiny-full|tiny-fp16) MODEL_NAME="ggml-tiny.bin" ;;
    base-full|base-fp16) MODEL_NAME="ggml-base.bin" ;;
    small-full|small-fp16) MODEL_NAME="ggml-small.bin" ;;
    *) echo "Modelo no reconocido: $1" >&2; echo "Usa --list-models para ver opciones." >&2; exit 2 ;;
  esac
  MODEL_URL="https://huggingface.co/ggerganov/whisper.cpp/resolve/main/$MODEL_NAME"
}

# Validar el nombre antes de instalar paquetes o descargar dependencias.
if [[ $MODEL_SELECTED == 1 ]]; then resolve_model "$WHISPER_MODEL"; fi

if [[ $LIST_MODELS == 1 ]]; then
  echo "Modelos disponibles (multilingües):"
  printf '  %-12s %s\n' tiny 'Q5_1, ~32 MB (Pi 2 GB)' base 'Q5_1, ~60 MB (Pi 8 GB)' small 'Q5_1, ~181 MB (experimental)' vosk 'desactivar Whisper' tiny-full 'sin cuantizar' base-full 'sin cuantizar' small-full 'sin cuantizar'
  printf "\nModelos descargados:\n"
  if compgen -G "$MODEL_DIR/*.bin" >/dev/null; then
    find "$MODEL_DIR" -maxdepth 1 -type f -name '*.bin' -printf '  %f (%s bytes)\n' | sort
  else
    echo "  (ninguno)"
  fi
  exit 0
fi

VOSK_NAME="vosk-model-small-es-0.42"
VOSK_URL="https://alphacephei.com/vosk/models/${VOSK_NAME}.zip"
VOICE_NAME="${SINTIA_VOICE:-es_MX-claude-high}"
CONF_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/sintia"
ENV_FILE="$CONF_DIR/env"

say()  { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[33m!  %s\033[0m\n' "$*"; }
# Ejecuta tareas largas con un indicador animado. El registro se muestra si falla.
run_with_spinner() {
  local message="$1"; shift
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
  # curl presenta porcentaje, velocidad y bytes restantes en terminales interactivos.
  curl --progress-bar -fL --retry 8 --retry-delay 3 --retry-all-errors -C - -o "$dest.part" "$url" && mv "$dest.part" "$dest"
}

# --regenerate cambia únicamente el modelo: no reinstala dependencias ni Vosk.
if [[ $REGENERATE_ONLY == 1 ]]; then
  mkdir -p "$CONF_DIR"; touch "$ENV_FILE"
  if [[ -n "$MODEL_NAME" ]]; then
    mkdir -p "$MODEL_DIR"
    if [[ ! -s "$MODEL_DIR/$MODEL_NAME" ]]; then
      [[ $OFFLINE == 1 ]] && { echo "Modo offline: falta $MODEL_DIR/$MODEL_NAME"; exit 1; }
      fetch "$MODEL_URL" "$MODEL_DIR/$MODEL_NAME" || { rm -f "$MODEL_DIR/$MODEL_NAME.part"; exit 1; }
    fi
    [[ -x venv/bin/python ]] || { echo "Primero ejecuta ./setup.sh --model tiny para instalar Sintia y su motor Whisper." >&2; exit 1; }
    venv/bin/python -c 'import pywhispercpp, numpy' >/dev/null 2>&1 || { echo "Falta pywhispercpp. Ejecuta ./setup.sh --model tiny para completar la instalación." >&2; exit 1; }
    tmp="$(mktemp)"; grep -v -E '^(SINTIA_WHISPER_MODEL|SINTIA_ASR_THREADS)=' "$ENV_FILE" > "$tmp" || true
    printf 'SINTIA_WHISPER_MODEL="%s"\nSINTIA_ASR_THREADS="2"\n' "$MODEL_DIR/$MODEL_NAME" >> "$tmp"
    cat "$tmp" > "$ENV_FILE"; rm -f "$tmp"
    echo "Modelo cambiado a $WHISPER_MODEL. Reinicia Sintia para cargarlo."
  else
    tmp="$(mktemp)"; grep -v -E '^(SINTIA_WHISPER_MODEL|SINTIA_ASR_THREADS)=' "$ENV_FILE" > "$tmp" || true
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
if [[ $OFFLINE == 1 ]]; then
  [[ -d wheels ]] || { echo "No existe ./wheels (créalo antes con --cache-wheels)"; exit 1; }
  run_with_spinner "Instalando dependencias Python (modo offline)" "${PIP[@]}" install --no-index --find-links wheels -r requirements.txt
else
  run_with_spinner "Instalando dependencias Python" "${PIP[@]}" install --retries 10 --timeout 30 -r requirements.txt
  if [[ $CACHE == 1 ]]; then say "Guardando paquetes en ./wheels"; run_with_spinner "Descargando paquetes para caché" "${PIP[@]}" download --retries 10 --timeout 30 -r requirements.txt -d wheels; fi
fi

# ---- 3. Modelo Vosk, detector de activación y respaldo de transcripción
say "Modelo Vosk"
if [[ -d "$VOSK_NAME/am" ]]; then echo "Ya está: $VOSK_NAME"
else
  rm -rf "$VOSK_NAME"
  if [[ ! -f "downloads/$VOSK_NAME.zip" ]]; then
    [[ $OFFLINE == 1 ]] && { echo "Sin internet y falta downloads/$VOSK_NAME.zip"; exit 1; }
    fetch "$VOSK_URL" "downloads/$VOSK_NAME.zip" || { echo "No pude descargar Vosk desde $VOSK_URL"; exit 1; }
  fi
  run_with_spinner "Extrayendo el modelo Vosk" unzip -q "downloads/$VOSK_NAME.zip" -d .; echo "Listo: $VOSK_NAME"
fi

# ---- 4. Motor/modelo Whisper.cpp (opcional, integrado en sintia.py)
if [[ $MODEL_SELECTED == 1 ]]; then
  mkdir -p "$CONF_DIR"; touch "$ENV_FILE"
  if [[ -n "$MODEL_NAME" ]]; then
    say "Modelo Whisper.cpp: $WHISPER_MODEL"
    mkdir -p "$MODEL_DIR"
    if [[ -s "$MODEL_DIR/$MODEL_NAME" ]]; then echo "Ya descargado: $MODEL_NAME"
    else
      [[ $OFFLINE == 1 ]] && { echo "Modo offline: falta $MODEL_DIR/$MODEL_NAME"; exit 1; }
      fetch "$MODEL_URL" "$MODEL_DIR/$MODEL_NAME" || { rm -f "$MODEL_DIR/$MODEL_NAME.part"; echo "Falló la descarga de $MODEL_NAME"; exit 1; }
    fi
    tmp="$(mktemp)"
    grep -v -E '^(SINTIA_WHISPER_MODEL|SINTIA_ASR_THREADS)=' "$ENV_FILE" > "$tmp" || true
    printf 'SINTIA_WHISPER_MODEL="%s"\nSINTIA_ASR_THREADS="2"\n' "$MODEL_DIR/$MODEL_NAME" >> "$tmp"
    cat "$tmp" > "$ENV_FILE"; rm -f "$tmp"
    echo "Whisper activado: $MODEL_DIR/$MODEL_NAME"
  else
    tmp="$(mktemp)"
    grep -v -E '^(SINTIA_WHISPER_MODEL|SINTIA_ASR_THREADS)=' "$ENV_FILE" > "$tmp" || true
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
if ! grep -Eq '^ANTHROPIC_API_KEY=.+' "$ENV_FILE" && [[ -t 0 ]]; then
  read -rsp "Pega tu ANTHROPIC_API_KEY (no se verá; Enter para saltar): " key; echo
  if [[ -n "$key" ]]; then tmp="$(umask 077; mktemp)"; grep -v '^ANTHROPIC_API_KEY=' "$ENV_FILE" > "$tmp" || true; echo "ANTHROPIC_API_KEY=$key" >> "$tmp"; cat "$tmp" > "$ENV_FILE"; rm -f "$tmp"; fi
fi

# ---- 7. Acceso directo
mkdir -p "$HOME/.local/share/applications"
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

# ---- 8. Diagnóstico
say "Diagnóstico"
run_with_spinner "Ejecutando diagnóstico de Sintia" venv/bin/python sintia.py --doctor || true
echo
if [[ $MODEL_SELECTED == 1 && -n "$MODEL_NAME" ]]; then
  echo "Whisper integrado y seleccionado: $MODEL_DIR/$MODEL_NAME"
elif [[ $MODEL_SELECTED == 1 ]]; then
  echo "Motor seleccionado: Vosk"
fi
echo "Para abrirla: $DIR/venv/bin/python $DIR/sintia.py (o desde el menú: Sintia)"

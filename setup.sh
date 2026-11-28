#!/usr/bin/env bash
# Reconstruye Sintia desde cero: paquetes del sistema, venv, modelos y configuración.
# Se puede repetir sin miedo: solo hace lo que falta.
#
#   ./setup.sh                 instalación normal
#   ./setup.sh --recreate      borra y rehace el venv (útil si Python se actualizó)
#   ./setup.sh --cache-wheels  además guarda los paquetes en ./wheels para reinstalar sin internet
#   ./setup.sh --offline       instala solo desde ./wheels y ./downloads (sin internet)
#   ./setup.sh --no-apt        no toca paquetes del sistema
#   ./setup.sh --no-voice      no descarga la voz Piper (usará espeak-ng)
#
# Voz Piper distinta:  SINTIA_VOICE=es_ES-davefx-medium ./setup.sh
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

RECREATE=0 CACHE=0 OFFLINE=0 APT=1 VOICE=1
for a in "$@"; do
  case "$a" in
    --recreate) RECREATE=1 ;;
    --cache-wheels) CACHE=1 ;;
    --offline) OFFLINE=1 ;;
    --no-apt) APT=0 ;;
    --no-voice) VOICE=0 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "Opción desconocida: $a"; exit 1 ;;
  esac
done

VOSK_NAME="vosk-model-small-es-0.42"
VOSK_URL="https://alphacephei.com/vosk/models/${VOSK_NAME}.zip"
VOICE_NAME="${SINTIA_VOICE:-es_MX-claude-high}"
CONF_DIR="$HOME/.config/sintia"
ENV_FILE="$CONF_DIR/env"

say()  { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[33m!  %s\033[0m\n' "$*"; }

# Descarga con reanudación y reintentos (pensado para conexiones que se caen)
fetch() {
  local url="$1" dest="$2"
  mkdir -p "$(dirname "$dest")"
  curl -fL --retry 8 --retry-delay 3 --retry-all-errors -C - -o "$dest.part" "$url" && mv "$dest.part" "$dest"
}

# ---- 1. Paquetes del sistema
if [[ $APT == 1 && $OFFLINE == 0 ]] && command -v apt-get >/dev/null; then
  say "Paquetes del sistema"
  PKGS=(python3 python3-venv python3-tk libportaudio2 libasound2-plugins pulseaudio-utils alsa-utils espeak-ng curl unzip)
  missing=()
  for p in "${PKGS[@]}"; do dpkg -s "$p" >/dev/null 2>&1 || missing+=("$p"); done
  if ((${#missing[@]})); then
    SUDO=""; [[ $(id -u) -ne 0 ]] && SUDO="sudo"
    $SUDO apt-get install -y "${missing[@]}"
  else
    echo "Ya están todos."
  fi
fi

# ---- 2. Entorno virtual
say "Entorno virtual"
if [[ $RECREATE == 1 ]] || ! venv/bin/python -c 'import sys' >/dev/null 2>&1; then
  rm -rf venv
  python3 -m venv venv
  echo "venv creado con $(venv/bin/python --version)"
else
  echo "venv existente: $(venv/bin/python --version)"
fi

PIP=(venv/bin/python -m pip --disable-pip-version-check)
if [[ $OFFLINE == 1 ]]; then
  [[ -d wheels ]] || { echo "No existe ./wheels (créalo antes con --cache-wheels)"; exit 1; }
  "${PIP[@]}" install --no-index --find-links wheels -r requirements.txt
else
  "${PIP[@]}" install --retries 10 --timeout 30 -r requirements.txt
  if [[ $CACHE == 1 ]]; then
    say "Guardando paquetes en ./wheels"
    "${PIP[@]}" download --retries 10 --timeout 30 -r requirements.txt -d wheels
  fi
fi

# ---- 3. Modelo de reconocimiento (Vosk): imprescindible
say "Modelo Vosk"
if [[ -d "$VOSK_NAME/am" ]]; then
  echo "Ya está: $VOSK_NAME"
else
  rm -rf "$VOSK_NAME"
  if [[ ! -f "downloads/$VOSK_NAME.zip" ]]; then
    [[ $OFFLINE == 1 ]] && { echo "Sin internet y falta downloads/$VOSK_NAME.zip"; exit 1; }
    fetch "$VOSK_URL" "downloads/$VOSK_NAME.zip" || {
      echo "No pude descargar el modelo. Bájalo a mano de $VOSK_URL"
      echo "y déjalo en ./downloads/ (o descomprimido aquí), luego repite ./setup.sh"; exit 1; }
  fi
  unzip -q "downloads/$VOSK_NAME.zip" -d .
  echo "Listo: $VOSK_NAME (el .zip queda en ./downloads por si reconstruyes sin internet)"
fi

# ---- 4. Voz Piper (opcional: si falla se usa espeak-ng)
if [[ $VOICE == 1 ]]; then
  say "Voz Piper ($VOICE_NAME)"
  region="${VOICE_NAME%%-*}"; rest="${VOICE_NAME#*-}"
  family="${region%%_*}"; voice="${rest%-*}"; quality="${rest##*-}"
  base="https://huggingface.co/rhasspy/piper-voices/resolve/main/$family/$region/$voice/$quality/$VOICE_NAME"
  if [[ -f "voices/$VOICE_NAME.onnx" && -f "voices/$VOICE_NAME.onnx.json" ]]; then
    echo "Ya está."
  elif [[ $OFFLINE == 1 ]]; then
    warn "Sin internet: me quedo con espeak-ng"
  else
    if ! { fetch "$base.onnx" "voices/$VOICE_NAME.onnx" && fetch "$base.onnx.json" "voices/$VOICE_NAME.onnx.json"; }; then
      warn "No pude bajar la voz; Sintia usará espeak-ng. Reintenta con ./setup.sh más tarde."
    fi
  fi
fi

# ---- 5. Configuración (la clave NO se guarda en el proyecto)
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
#SINTIA_DEBUG=1
EOT
  )
fi
chmod 600 "$ENV_FILE"
if ! grep -Eq '^ANTHROPIC_API_KEY=.+' "$ENV_FILE" && [[ -t 0 ]]; then
  read -rsp "Pega tu ANTHROPIC_API_KEY (no se verá; Enter para saltar): " key; echo
  if [[ -n "$key" ]]; then
    tmp="$(umask 077; mktemp)"
    grep -v '^ANTHROPIC_API_KEY=' "$ENV_FILE" > "$tmp" || true
    echo "ANTHROPIC_API_KEY=$key" >> "$tmp"
    cat "$tmp" > "$ENV_FILE"; rm -f "$tmp"
  fi
fi

# ---- 6. Acceso directo en el menú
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

# ---- 7. Revisión final
say "Diagnóstico"
venv/bin/python sintia.py --doctor || true
echo
echo "Para abrirla:  $DIR/venv/bin/python $DIR/sintia.py   (o desde el menú: Sintia)"

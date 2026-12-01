# Registro de cambios

## 0.4.0 — 2026-11-30

- Se agrega `--pc` a los instaladores para activar Whisper Large-v3 Turbo Q5_0, verificado por SHA-256, y configurar cuatro hilos sin reemplazar el Vosk ligero de escucha continua.
- Se agrega `-p` al perfil PC para medir el modelo local con audio idéntico, calibrar CPU/hilos y seleccionar GPU solo cuando el backend Whisper instalado realmente la admite.
- Se añade una interfaz gráfica de instalación con progreso circular y bytes descargados, cancelación, limpieza confirmada de modelos/archivos descargados y botón para iniciar Sintia.
- Windows crea un acceso directo en el menú Inicio; `--no-gui` conserva el modo de instalación por terminal.
- Se añade `--compile` / `--compile-windows` y `--compile-linux` para empaquetar e instalar Sintia en el sistema actual, con recursos/modelos y accesos directos de usuario.
- Se añade control autenticado de cuatro salidas del ESP32 en la red local, conservando Arduino Cloud y Nextion.
- El control local solo opera dispositivos descubiertos y habilitados explícitamente en Ajustes.
- Los cambios de estado aplican valores explícitos a las variables Cloud y a las salidas, evitando alternar accidentalmente el estado.
- Se agrega configuración local del ESP32 en Ajustes y se documentan el token, la IP y las precauciones de red.

## 0.3.0 — 2026-11-30

- Se inicia la interfaz en pantalla completa, con acceso discreto a Ajustes y atajos F11/Esc.
- Se agrega integración opcional con Home Assistant para descubrir, configurar, encender y apagar luces sin editar código.
- Sintia entiende órdenes directas de encendido y apagado, y pide aclaración si hay varias luces posibles.
- La integración limita las órdenes a luces configuradas, protege tokens locales y requiere HTTPS para servidores fuera de la red local.

## 0.2.0 — 2026-11-28

- Se limita la memoria pendiente de síntesis y reproducción con colas acotadas y contrapresión.
- Se añade cancelación de frases pendientes y cierre inmediato del flujo de audio.
- Se incorpora interrupción por voz durante el pensamiento y la reproducción, conservando audio previo para transcribir el nuevo turno.
- Se reducen los bloques de captura del micrófono, se agrupan segmentos separados por pausas naturales y se conservan respuestas cortas como «sí» y «no».
- Se evita descartar silenciosamente el audio más reciente cuando la cola se llena.
- Se limita el historial persistente por número de mensajes y tamaño total.
- Se separan las rutas de configuración y datos para Linux y Windows.
- Se añade respaldo de voz mediante pyttsx3 y reproducción WAV con Windows SAPI/winsound cuando PortAudio no esté disponible.
- Se añade `setup.ps1` para Windows y se amplía `setup.sh` para Debian/Ubuntu, Fedora, Arch y openSUSE.
- Se documentan instalación, configuración, diagnóstico y ajuste de sensibilidad de interrupción.

## 0.2.1 — 2026-11-28

- Windows: separar dependencias y usar SAPI/pyttsx3 por defecto.
- Evitar que la ausencia de una rueda compatible de `onnxruntime` bloquee toda la instalación de Sintia.
- El motor Piper sigue disponible en Linux; en Windows puede añadirse manualmente cuando el entorno sea compatible.

## 0.2.2 — 2026-11-28

- Se integra `pywhispercpp` para usar modelos Whisper.cpp locales al transcribir frases completas.
- Vosk permanece activo para la escucha continua, la detección de la palabra de activación y como respaldo si Whisper no está disponible o falla.
- Se añade conversión de audio PCM mono a float32 de 16 kHz para Whisper, incluyendo remuestreo cuando el micrófono utiliza otra frecuencia.
- Se limita Whisper a un máximo configurable de hilos (`SINTIA_ASR_THREADS`, por defecto 2) para reservar CPU al audio y a la interfaz.
- Los instaladores Linux y Windows aceptan `--model` / `--modelo` y `--regenerate` / `--regenerar-modelo` para descargar y activar `tiny`, `base` o `small` cuantizados Q5_1. `--regenerate` cambia el modelo sin repetir la instalación completa.
- Se añade `--model vosk` para desactivar Whisper y volver al motor Vosk; los modelos descargados se conservan para cambiar sin volver a descargarlos.
- Se amplía el diagnóstico para mostrar el modelo Whisper seleccionado y advertir si se usará el respaldo Vosk.

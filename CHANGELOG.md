# Registro de cambios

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

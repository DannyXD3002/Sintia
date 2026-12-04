# Sintia — mejoras experimentales

Laboratorio aislado. No modifica ni reemplaza módulos estables de la raíz.

## Incluye
- Memoria SQLite categorizada y recuperación semántica ligera TF-IDF/coseno (sin servicios externos).
- Personalidad adaptable por contexto.
- Detector de actividad de voz (VAD) con umbral de ruido adaptativo.
- Seguimiento conversacional sin repetir palabra de activación.
- Herramientas con lista permitida: navegador predeterminado, archivos limitados al workspace, búsqueda web en navegador y diagnóstico de desarrollo.
- Automatizaciones declarativas con confirmación explícita.
- Pruebas unitarias y CI.

## Límites
La versión estable ya implementa escucha continua, seguimiento con `SINTIA_FOLLOWUP`, detección de interrupciones (`SINTIA_BARGE_THRESHOLD`) y streaming cancelable. Este laboratorio no sustituye esos mecanismos: aporta un VAD independiente para evaluarlos sin arriesgar la ruta de audio actual. Hay que calibrarlo con micrófono/altavoces reales antes de conectarlo.

Las herramientas no ejecutan comandos arbitrarios ni permiten rutas fuera del workspace. Las automatizaciones requieren confirmación. Abrir navegador usa el predeterminado de Linux/Windows. La búsqueda abre Google en el navegador; no extrae resultados. La lectura web directa acepta solo HTTPS y limita el tamaño.

## Pruebas
Desde la raíz:
```bash
python -m unittest discover -s sintia-mejoras-pruevas/tests -v
python -m compileall -q sintia-mejoras-pruevas
```

No importes estos módulos desde `sintia.py` todavía. Valida primero la suite y prueba audio/sistema en Linux y Windows. Es candidata a integración posterior, no reemplazo automático.

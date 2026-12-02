# Sintia

Asistente de voz de escritorio con Vosk, Whisper.cpp opcional, Piper y Claude.

## Requisitos

- Python 3.10 o superior.
- Micrófono y salida de audio funcionales.
- Una clave de API de Anthropic solo si quieres respuestas generales con Claude.
- Conexión a Internet durante la instalación para descargar dependencias y modelos.

## Instalación en Linux

En Debian/Ubuntu, Fedora, Arch Linux y openSUSE:

```bash
chmod +x setup.sh
./setup.sh             # instalación estándar
# En una PC de escritorio, puedes usar en su lugar:
./setup.sh --pc
```

El instalador crea `venv/`, instala las dependencias, descarga el modelo español de Vosk y la voz Piper, y crea la configuración local. Si seleccionas Whisper, también descarga el modelo elegido y lo activa en Sintia. En distribuciones no reconocidas, instala Python, Tk, PortAudio y espeak-ng manualmente antes de ejecutar el script.

Por defecto, `setup.sh` abre una interfaz gráfica con el componente actual, un indicador circular y el progreso de descarga en MB. El botón **Cancelar instalación** detiene el proceso; luego puedes usar **Borrar contenido descargado** para quitar modelos, la voz Piper predeterminada y el ZIP de Vosk. Esa limpieza conserva la configuración, el historial y el entorno de Python. Si Tkinter falta, el instalador intenta instalarlo con el gestor del sistema; también puedes ejecutar `./setup.sh --no-gui` para usar la terminal.

Para instalar o cambiar el modelo de reconocimiento:

```bash
./setup.sh --model tiny       # instalar y activar Tiny Q5_1
./setup.sh --regenerate base  # cambiar a Base Q5_1
./setup.sh --regenerate small # probar Small Q5_1
./setup.sh --pc               # perfil PC: Large-v3 Turbo Q5_0
./setup.sh --pc -p            # calibrar el perfil con una prueba de rendimiento
./setup.sh --compile          # además, compilar e instalar Sintia en esta distro
./setup.sh --compile-linux --pc -p
./setup.sh --model vosk       # desactivar Whisper y usar Vosk
./setup.sh --list-models      # ver opciones y modelos descargados
```

`--modelo` y `--regenerar-modelo` son alias en español. `--regenerate` está pensado para las siguientes pruebas: solo descarga/activa el modelo y actualiza la configuración, sin reinstalar dependencias ni volver a descargar Vosk. Reutiliza el archivo si ya está descargado. Primero realiza la instalación normal con `--model` (o sin argumentos). Para una Raspberry Pi 4 de 2 GB empieza por `tiny`; en una de 8 GB puedes probar `base`. `small` es experimental y puede tardar mucho por la CPU de la Pi.

`--pc` es una instalación completa con el perfil de escritorio: instala dependencias, descarga Vosk y activa Whisper Large-v3 Turbo cuantizado Q5_0 (unos 550 MB), configurando hasta 4 hilos para mejorar la transcripción. Puede consumir bastante CPU y memoria; en equipos modestos usa `--model small` o `--model base`. Vosk se mantiene ligero para la escucha continua y la palabra de activación, y sirve de respaldo.

Añade `-p` (`./setup.sh --pc -p`) para ejecutar una calibración al terminar la instalación. Sintia revisa el sistema operativo, CPU, RAM y GPU; luego carga el mismo modelo y prueba el mismo audio sintético local con distintos números de hilos en CPU y, si el motor lo admite, en GPU. Mide tiempo, uso de CPU, memoria del proceso, RAM disponible y VRAM NVIDIA cuando `nvidia-smi` está instalado. El porcentaje de CPU puede superar 100% si se usan varios núcleos. Guarda los hilos y el backend más rápidos en la configuración local; reinicia Sintia para aplicarlos. Es una prueba de velocidad, no de precisión de reconocimiento. No descarga audio de prueba ni llena deliberadamente la RAM o VRAM.

`--doctor` distingue entre adaptador gráfico detectado y backend GPU compilado dentro de Whisper.cpp. Al instalar un modelo Whisper en Windows o Linux, Sintia puede intentar preparar Vulkan automáticamente. En Windows puede instalar MSVC Build Tools y Vulkan SDK mediante `winget`; en Linux puede instalar paquetes de compilación con el gestor de la distribución y pedir `sudo`. Estas descargas pueden ocupar varios GB y tardar bastante. Si el proceso falla o la compilación no es compatible, la instalación continúa con CPU. `--offline` omite el intento en Linux y `--no-apt` evita instalar paquetes del sistema. Esto no instala controladores ni garantiza que Vulkan sea más rápido: usa `--pc -p` para comparar el rendimiento en ese equipo. Una compilación Vulkan correcta permite intentar el backend, pero no se considera GPU activa hasta que Whisper.cpp acepta la carga del modelo con GPU.

`--compile` y `--compile-linux` empaquetan e instalan Sintia para la distribución Linux detectada en el equipo actual. Se pueden combinar con `--pc -p`. La instalación es solo para tu usuario (`~/.local/opt/sintia`) y el menú de aplicaciones se actualiza para abrir el ejecutable. PyInstaller y los recursos de Vosk, Piper disponibles y el Whisper seleccionado se incluyen cuando corresponde. No requiere permisos de administrador para instalar Sintia. No es un paquete `.deb`/`.rpm` ni una compilación cruzada: para Windows debes compilar desde Windows, y una compilación Linux está destinada a esta distribución y sus bibliotecas del sistema. Con `--offline`, asegúrate de haber guardado también las dependencias opcionales de compilación en `wheels` usando `--cache-wheels`.

El modelo Whisper queda incluido en el paquete como una copia del modelo seleccionado al compilar. Si luego cambias el modelo y quieres que la app instalada siga siendo independiente de la carpeta del proyecto, vuelve a compilar, por ejemplo `./setup.sh --compile-linux --model base`.

Los instaladores descargan Whisper desde una revisión fijada y verifican sus sumas SHA-256 oficiales; si un archivo no coincide, lo vuelven a descargar (o abortan si no hay conexión) y no lo activan hasta validarlo. También comprueban que Vosk se haya extraído con su archivo principal.

Vosk sigue funcionando en segundo plano para detectar la palabra de activación y mantener el mecanismo de escucha/interrupción. Whisper.cpp procesa la frase completa al terminar de hablar. Para Whisper, Sintia informa por separado: GPU detectada por el sistema, backend GPU compilado y resultado de inicialización del modelo. Si se solicita GPU pero no hay backend compatible o falla la inicialización, reintenta explícitamente en CPU y registra el motivo; nunca etiqueta ese resultado como GPU. Si la carga CPU también falla o una transcripción supera el tiempo límite, vuelve a utilizar el texto de Vosk. Una carga correcta con `use_gpu=True` confirma que Whisper.cpp aceptó el contexto GPU, pero `pywhispercpp` no expone una API portable que permita demostrar qué dispositivo ejecutó cada operación; por eso no se presenta como telemetría de uso real. La primera carga de Whisper consume memoria adicional y la transcripción puede tardar varios segundos, según el modelo y el equipo.

Para iniciar:

```bash
./venv/bin/python sintia.py
```

## Instalación en Windows 10/11

Instala Python 3.10+ desde [python.org](https://www.python.org/downloads/) y marca **Add Python to PATH**. Asegúrate de incluir Tcl/Tk en el instalador de Python.

Abre PowerShell en la carpeta de Sintia. Para instalar el perfil de PC:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\setup.ps1 --pc
```

El instalador abre la misma interfaz gráfica de progreso, permite cancelar y limpiar las descargas indicadas arriba, y al terminar ofrece **Ejecutar Sintia**. También crea un acceso directo de Sintia en el menú Inicio de Windows. Usa `.\setup.ps1 --no-gui` para instalar desde la terminal. Python debe incluir Tcl/Tk para mostrar la interfaz.

Para que además mida tu equipo y seleccione la configuración más rápida, ejecuta `.\setup.ps1 --pc -p` en lugar del comando anterior. Si todavía no quieres configurar la clave de Anthropic, puedes agregar `--skip-api-key`, por ejemplo `.\setup.ps1 --pc -p --skip-api-key`. Para una instalación estándar, ejecuta `.\setup.ps1` sin `--pc`.

Para compilar e instalar la aplicación nativa para Windows, ejecuta `.\setup.ps1 --compile` o `.\setup.ps1 --compile-windows`. También puedes combinarlo con el perfil PC, por ejemplo `.\setup.ps1 --compile-windows --pc -p`. El ejecutable y su acceso directo quedan para tu usuario en `%LOCALAPPDATA%\Programs\Sintia` y el menú Inicio. La compilación no es cruzada: `setup.ps1` no genera ejecutables Linux.

El modelo Whisper queda incluido en el paquete como una copia del modelo seleccionado al compilar. Si luego cambias el modelo y quieres que la app instalada siga siendo independiente de la carpeta del proyecto, vuelve a compilar, por ejemplo `.\setup.ps1 --compile-windows --model base`.

Después de instalar, puedes cambiar el modelo:

```powershell
.\setup.ps1 --regenerate base
.\setup.ps1 --model vosk
.\setup.ps1 --list-models
```

`--pc` instala Sintia completa, no solo el modelo. Al terminar, inicia la app con:

```powershell
.\.venv\Scripts\python.exe .\sintia.py
```

La prueba `-p` mide el modelo Large-v3 Turbo con muestras sintéticas locales idénticas, compara varios números de hilos y, si la compilación de Whisper ofrece un backend GPU compatible, también la ejecución en GPU. Mide tiempo, uso de CPU, RAM del proceso y RAM disponible; mide uso de VRAM NVIDIA si `nvidia-smi` está instalado. El porcentaje de CPU puede superar 100% si se usan varios núcleos. Guarda `SINTIA_ASR_THREADS` y `SINTIA_ASR_USE_GPU` en `%APPDATA%\Sintia\env`. Es una prueba de velocidad, no de precisión de reconocimiento, y puede tardar varios minutos. Durante la instalación, Sintia intenta preparar Vulkan automáticamente cuando detecta una GPU compatible. Si falla o el equipo es compatible solo con CPU, la calibración continúa con CPU. En macOS no se intenta instalar ni compilar el backend GPU; se conserva el uso de CPU.

Para comprobar la instalación sin iniciar la interfaz:

```powershell
.\.venv\Scripts\python.exe .\sintia.py --doctor
```

## Configuración

La clave `ANTHROPIC_API_KEY` se guarda fuera del repositorio:

- Linux: `${XDG_CONFIG_HOME:-~/.config}/sintia/env`
- Windows: `%APPDATA%\Sintia\env`

El historial también se guarda en el directorio de datos del usuario, no dentro del repositorio.
Los errores se registran en `sintia.log` dentro de `logs` en ese directorio de datos; se conservan como máximo tres archivos rotativos y no se guarda el historial de conversación. Sintia también evita abrir una segunda instancia y muestra el estado mientras carga o transcribe.

Variables opcionales:

- `SINTIA_MODEL`: modelo de Claude.
- `SINTIA_MIC`: número o fragmento del nombre del micrófono.
- `SINTIA_SPEAKER`: número o fragmento del nombre de la salida.
- `SINTIA_SPEED`: velocidad de Piper.
- `SINTIA_FOLLOWUP`: segundos de seguimiento sin repetir la palabra de activación.
- `SINTIA_BARGE_THRESHOLD`: sensibilidad de la interrupción por voz (valor inicial `0.028`; menor = más sensible).
- `SINTIA_WHISPER_MODEL`: ruta al modelo Whisper.cpp seleccionado por el instalador.
- `SINTIA_ASR_THREADS`: hilos de CPU para Whisper (por defecto 2; en Raspberry Pi conviene mantenerlo bajo).
- `SINTIA_ASR_TIMEOUT`: segundos máximos que puede bloquear una transcripción Whisper (por defecto 4; si se supera, usa Vosk).
- `SINTIA_REMEMBER=0`: desactiva el historial persistente.

## Control de luces con Home Assistant

Esta integración es opcional y no requiere instalar paquetes adicionales. Necesitas Home Assistant funcionando y las luces visibles allí como entidades `light.*`. Tener un dispositivo agregado a Google Home no lo conecta automáticamente con Home Assistant ni con Sintia: si quieres usar esta integración, primero debe estar disponible en Home Assistant.

1. En Home Assistant, crea un token desde tu perfil: **Seguridad → Tokens de acceso de larga duración**. Cópialo y guárdalo de forma privada; no lo publiques ni lo envíes a nadie.
2. Inicia Sintia y abre **Ajustes** con el engranaje de la esquina inferior derecha.
3. En **Conexión con Home Assistant**, introduce la dirección y el token. Para una instalación local puedes usar `http://homeassistant.local:8123` o `http://` seguido de la IP privada y el puerto de Home Assistant. Para una dirección fuera de tu red local usa HTTPS.
4. Pulsa **Conectar y buscar luces**, selecciona las entidades que quieres controlar, asígnales nombres fáciles de decir y agrégalas a la lista configurada.
5. Prueba los botones **Encender** y **Apagar**. Después puedes decir, por ejemplo, «prende la luz de la sala» o «apaga la luz de la sala». Si no indicas cuál y hay varias, Sintia te pedirá el nombre.

Sintia solo envía órdenes de encendido y apagado a las luces que agregaste; no ejecuta servicios arbitrarios de Home Assistant. La dirección, el token y las luces se guardan en los datos locales de Sintia, fuera del repositorio. Home Assistant es independiente del control local del ESP32 descrito abajo: puedes usar uno, el otro o ambos.

El modo de pantalla completa se puede alternar con **F11** y salir con **Esc**.

## Control local del ESP32

El sketch [skech.ino](./skech.ino) incluye un servidor HTTP local para que Sintia controle cuatro salidas del ESP32, sin una API premium de Arduino. El computador y el ESP32 deben estar en la misma red local. Esta conexión directa no depende de Home Assistant ni de Google Home; el sketch conserva Arduino Cloud y Nextion.

### Preparar y subir el sketch en Arduino IoT Cloud

1. Abre el Thing existente en Arduino IoT Cloud y su sketch. Usa el archivo `skech.ino` de este proyecto como referencia para actualizar el archivo principal. Conserva el `thingProperties.h`, las variables del Thing y la configuración Wi‑Fi que Arduino Cloud ya generó; no reemplaces ni publiques tus archivos de secretos.
2. Abre Sintia y entra en **Ajustes → ESP32 en la red local**. Pulsa **Generar y copiar token**. Sintia crea un token aleatorio seguro y lo coloca en el campo de configuración y en el portapapeles.

3. En el archivo privado `arduino_secrets.h` del Thing, agrega la definición siguiente y pega el token generado. No uses literalmente el texto de ejemplo:

   ```cpp
   #define SECRET_SINTIA_LOCAL_TOKEN "PEGA_AQUI_EL_TOKEN_GENERADO"
   ```

   Debe tener al menos 32 caracteres. Usa exactamente el mismo token en Sintia. No lo pongas en `skech.ino`, el README, ni en un repositorio público.
4. Compila y sube el sketch actualizado desde Arduino IoT Cloud. Abre el Monitor Serie a **9600 baudios**. Cuando el ESP32 se conecte al Wi‑Fi, copia la IP que aparece después de `Sintia LAN control ready at http://`. Si ves `Sintia LAN control disabled`, revisa que el token esté definido correctamente.
5. En Sintia, escribe `http://` seguido de la IP (por ejemplo, `http://192.168.1.50`). El token generado ya estará en el campo; si cerraste Ajustes, pégalo de nuevo. Pulsa **Conectar y buscar**.
6. Selecciona una salida disponible, escribe el nombre que quieras usar al hablar y pulsa **Agregar salida**. Repite para las salidas que autorices. Prueba con **Activar** y **Desactivar** y luego prueba una orden de voz, por ejemplo «activa el riego uno» o «desactiva la zona dos».

### Salidas que reconoce el sketch

El `.ino` limita el servidor a estas cuatro salidas; los controles locales llaman a las mismas funciones que actualizan la salida, la variable correspondiente de Arduino Cloud y el texto de estado de Nextion:

| Identificador | Nombre inicial | GPIO controlado |
| --- | --- | ---: |
| `riego1` | Riego 1 | 22 |
| `riego2` | Riego 2 | 23 |
| `zone1` | Zona 1 | 33 |
| `zone2` | Zona 2 | 32 |

El contrato que usa Sintia en este sketch es `GET /api/sintia/devices` para descubrir las salidas y `POST /api/sintia/control` con `id` y `state=on` o `state=off` para controlarlas. Ambas rutas exigen el encabezado `Authorization: Bearer <token>`. No se exponen las salidas PWM de los pines 12 y 14 mediante esta API.

El servidor se desactiva si el token no está definido o tiene menos de 32 caracteres. El token viaja por HTTP sin cifrado: úsalo solo en una red de confianza y nunca abras ni reenvíes el puerto 80 a Internet. Reserva la IP del ESP32 en el router para que no cambie. Comprueba qué equipo físico controla cada GPIO antes de habilitarlo. La IP, el token y las salidas elegidas se guardan localmente en `esp32_lan.json`, fuera del repositorio.

El reconocimiento de voz y los controles locales funcionan sin una clave de Anthropic; la clave solo se solicita al hacer una pregunta general.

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


## Memoria local de largo plazo

Sintia conserva dos capas de memoria en el equipo:

- **Historial reciente:** mantiene el contexto inmediato de la conversación en `history.json`.
- **Memoria de largo plazo:** guarda turnos completos en una base SQLite local (`memory.sqlite3`) y recupera los más relacionados con la consulta actual para añadirlos al contexto del modelo.

La memoria de largo plazo funciona sin modelos de embeddings ni servicios externos: usa coincidencia de términos local. No modifica ni entrena el modelo de IA. La respuesta se genera con el proveedor configurado (actualmente Claude), que recibe los recuerdos recuperados como contexto.

Ubicación de los datos:
- Linux: `~/.local/share/sintia/memory.sqlite3` (o `$XDG_DATA_HOME/sintia/memory.sqlite3`).
- Windows: `%LOCALAPPDATA%\Sintia\memory.sqlite3`.

La memoria se activa junto con el historial persistente. Para desactivar ambos, configura `SINTIA_REMEMBER=0`. La orden de voz para olvidar la conversación también borra los recuerdos de largo plazo. La base local conserva como máximo los últimos 1000 turnos.

Los recuerdos son locales al equipo y no se sincronizan entre instalaciones. Cuando Sintia consulta un recuerdo relevante, el texto recuperado se envía al proveedor de IA como parte de la solicitud, igual que el historial de conversación.

Pruebas: `python -m unittest test_sintia_memory.py`.

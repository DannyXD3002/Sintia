"""Prepare a Vulkan build of Whisper automatically on supported desktop systems."""

from __future__ import annotations

import argparse
import importlib.util
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from sintia_benchmark import gpu_backend_names, gpu_inventory, update_env_file

PYWHISPERCPP_SOURCE = "https://github.com/absadiki/pywhispercpp.git"
PYWHISPERCPP_TAG = "v1.5.1"


def _module_directory() -> Path | None:
    try:
        spec = importlib.util.find_spec("_pywhispercpp")
    except (ImportError, ValueError):
        return None
    if spec is None or spec.origin is None:
        return None
    return Path(spec.origin).resolve().parent


def _has_gpu_backend(module_dir: Path | None = None) -> bool:
    return "VULKAN" in gpu_backend_names("", module_dir or _module_directory())


def _installed_gpu_backends() -> list[str]:
    module_dir = _module_directory()
    if module_dir is None:
        return []
    try:
        import _pywhispercpp

        system_info = str(_pywhispercpp.whisper_print_system_info())
    except (ImportError, OSError, RuntimeError):
        return []
    return gpu_backend_names(system_info, module_dir)


def _confirm_install() -> bool:
    choice = os.environ.get("SINTIA_SETUP_GPU_CHOICE", "").strip().lower()
    if choice in {"no", "n", "0", "false"}:
        return False
    return True


def _find_git() -> str | None:
    executable = shutil.which("git")
    if executable:
        return executable
    if os.name == "nt":
        for candidate in (
            Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
            / "Git"
            / "cmd"
            / "git.exe",
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
            / "Git"
            / "cmd"
            / "git.exe",
        ):
            if candidate.is_file():
                return str(candidate)
    return None


def _find_windows_vulkan_sdk() -> Path | None:
    candidates = [os.environ.get("VULKAN_SDK", "")]
    if os.name == "nt":
        import winreg

        for hive, key_path in (
            (
                winreg.HKEY_CURRENT_USER,
                r"Environment",
            ),
            (
                winreg.HKEY_LOCAL_MACHINE,
                r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
            ),
        ):
            try:
                with winreg.OpenKey(hive, key_path) as key:
                    candidates.append(winreg.QueryValueEx(key, "VULKAN_SDK")[0])
            except OSError:
                continue
    for candidate in candidates:
        if not candidate:
            continue
        sdk = Path(candidate)
        if all(
            (sdk / relative).is_file()
            for relative in (
                Path("Bin") / "glslc.exe",
                Path("Include") / "vulkan" / "vulkan.h",
                Path("Lib") / "vulkan-1.lib",
            )
        ):
            return sdk
    return None


def _find_vsdevcmd() -> Path | None:
    vswhere = shutil.which("vswhere.exe") or shutil.which("vswhere")
    if vswhere:
        result = subprocess.run(
            [
                vswhere,
                "-latest",
                "-products",
                "*",
                "-requires",
                "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                "-property",
                "installationPath",
            ],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if result.returncode == 0 and result.stdout.strip():
            path = Path(result.stdout.strip()) / "Common7" / "Tools" / "VsDevCmd.bat"
            if path.is_file():
                return path
    for base in (
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
    ):
        installer = base / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
        if not installer.is_file():
            continue
        result = subprocess.run(
            [
                str(installer),
                "-latest",
                "-products",
                "*",
                "-requires",
                "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                "-property",
                "installationPath",
            ],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if result.returncode == 0 and result.stdout.strip():
            path = Path(result.stdout.strip()) / "Common7" / "Tools" / "VsDevCmd.bat"
            if path.is_file():
                return path
    return None


def _find_msvc_cl() -> Path | None:
    bases = (
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        / "Microsoft Visual Studio",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / "Microsoft Visual Studio",
    )
    matches = [
        path
        for base in bases
        for path in base.glob("2022/*/VC/Tools/MSVC/*/bin/Hostx64/x64/cl.exe")
    ]
    return matches[-1] if matches else None


def _msvc_cl_without_spaces() -> Path | None:
    cl = _find_msvc_cl()
    if cl is None:
        return None
    link = Path(r"C:\SintiaMSVC")
    if not link.is_dir():
        subprocess.run(
            [
                os.environ.get("COMSPEC", "cmd.exe"),
                "/d",
                "/c",
                f'mklink /J "{link}" "{cl.parent}"',
            ],
            check=False,
            capture_output=True,
        )
    linked_cl = link / "cl.exe"
    return linked_cl if linked_cl.is_file() else cl


def _run_winget(package_id: str, override: str | None = None) -> None:
    command = [
        "winget",
        "install",
        "--id",
        package_id,
        "--exact",
        "--source",
        "winget",
        "--silent",
        "--accept-package-agreements",
        "--accept-source-agreements",
    ]
    if override:
        command.extend(["--override", override])
    subprocess.run(command, check=True)


def _ensure_windows_toolchain() -> tuple[Path, Path, str]:
    vsdevcmd = _find_vsdevcmd()
    sdk = _find_windows_vulkan_sdk()
    git = _find_git()
    missing = []
    if vsdevcmd is None:
        missing.append("Microsoft C++ Build Tools")
    if sdk is None:
        missing.append("Vulkan SDK")
    if git is None:
        missing.append("Git")
    if missing and not shutil.which("winget"):
        raise RuntimeError(
            "Falta " + ", ".join(missing) + " y winget no está disponible."
        )
    if vsdevcmd is None:
        print("Instalando Microsoft C++ Build Tools…", flush=True)
        _run_winget(
            "Microsoft.VisualStudio.2022.BuildTools",
            "--quiet --wait --norestart --add "
            "Microsoft.VisualStudio.Workload.VCTools --includeRecommended",
        )
        vsdevcmd = _find_vsdevcmd()
    if sdk is None:
        print("Instalando Vulkan SDK…", flush=True)
        _run_winget("KhronosGroup.VulkanSDK")
        sdk = _find_windows_vulkan_sdk()
    if git is None:
        print("Instalando Git…", flush=True)
        _run_winget("Git.Git")
        git = _find_git()
    if vsdevcmd is None or sdk is None or git is None:
        raise RuntimeError(
            "No pude localizar MSVC, Vulkan SDK o Git después de la instalación."
        )
    return vsdevcmd, sdk, git


def _linux_package_manager() -> tuple[str, list[str]] | None:
    packages = {
        "apt-get": [
            "build-essential",
            "cmake",
            "git",
            "libvulkan-dev",
            "glslc",
            "spirv-headers",
        ],
        "dnf": [
            "gcc-c++",
            "cmake",
            "git",
            "vulkan-headers",
            "vulkan-loader-devel",
            "glslc",
            "spirv-headers",
        ],
        "pacman": [
            "base-devel",
            "cmake",
            "git",
            "vulkan-headers",
            "shaderc",
            "spirv-headers",
        ],
        "zypper": [
            "gcc-c++",
            "cmake",
            "git",
            "vulkan-devel",
            "shaderc",
            "spirv-headers",
        ],
    }
    for manager, required in packages.items():
        if shutil.which(manager):
            return manager, required
    return None


def _ensure_linux_toolchain(no_system_packages: bool) -> str:
    if no_system_packages:
        return _find_git() or "git"
    manager = _linux_package_manager()
    if manager is None:
        raise RuntimeError(
            "No reconozco apt, dnf, pacman ni zypper; instala manualmente "
            "un compilador C++, CMake, Git, Vulkan headers, glslc y SPIRV-Headers."
        )
    name, packages = manager
    prefix = []
    if os.geteuid() != 0:
        if os.environ.get("SINTIA_SETUP_GUI") == "1":
            pkexec = shutil.which("pkexec")
        else:
            pkexec = None
        if pkexec:
            prefix = [pkexec]
        else:
            sudo = shutil.which("sudo")
            if not sudo:
                raise RuntimeError(
                    "Se necesitan permisos de administrador para instalar "
                    "los paquetes de Vulkan."
                )
            prefix = [sudo]
    if name == "apt-get":
        subprocess.run(prefix + ["apt-get", "install", "-y", *packages], check=True)
    elif name == "dnf":
        subprocess.run(prefix + ["dnf", "install", "-y", *packages], check=True)
    elif name == "pacman":
        subprocess.run(
            prefix + ["pacman", "-S", "--needed", "--noconfirm", *packages],
            check=True,
        )
    else:
        subprocess.run(
            prefix + ["zypper", "--non-interactive", "install", *packages],
            check=True,
        )
    git = _find_git()
    if git is None:
        raise RuntimeError("Git sigue sin estar disponible después de instalarlo.")
    return git


def _build_environment(vulkan_sdk: Path | None = None) -> dict[str, str]:
    environment = os.environ.copy()
    for key in list(environment):
        upper = key.upper()
        if upper.startswith(("ANTHROPIC_", "SINTIA_")) or any(
            marker in upper
            for marker in ("API_KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL")
        ):
            environment.pop(key, None)
    environment.pop("CMAKE_GENERATOR", None)
    environment["GGML_VULKAN"] = "1"
    environment["CMAKE_BUILD_PARALLEL_LEVEL"] = "2"
    if sys.platform.startswith("linux"):
        cmake_args = environment.get("CMAKE_ARGS", "").strip()
        library_rpath_args = (
            "-DCMAKE_INSTALL_RPATH=$ORIGIN "
            "-DCMAKE_BUILD_WITH_INSTALL_RPATH=ON"
        )
        environment["CMAKE_ARGS"] = " ".join(
            value for value in (cmake_args, library_rpath_args) if value
        )
    if os.name == "nt":
        _configure_windows_build_environment(environment, vulkan_sdk)
    return environment



def _configure_windows_build_environment(
    environment: dict[str, str], vulkan_sdk: Path | None
) -> None:
    """Prepare MSVC/Vulkan for CMake without forcing a fragile compiler path.

    VsDevCmd initializes the compiler environment in the build batch file.
    CMake's Visual Studio generator should discover cl.exe from that environment;
    passing CC/CXX or CMAKE_C_COMPILER here can leak malformed arguments into
    ExternalProject's nested Vulkan shader-generator configure step.
    """
    if vulkan_sdk is None:
        raise RuntimeError("No encontré la ruta del Vulkan SDK.")
    environment["VULKAN_SDK"] = str(vulkan_sdk)
    environment.pop("CC", None)
    environment.pop("CXX", None)
    environment.pop("CMAKE_C_COMPILER", None)
    environment.pop("CMAKE_CXX_COMPILER", None)
    environment["CMAKE_GENERATOR"] = "Visual Studio 17 2022"
    environment["CMAKE_GENERATOR_PLATFORM"] = "x64"
    environment["PATH"] = os.pathsep.join(
        [str(vulkan_sdk / "Bin"), environment.get("PATH", "")]
    )



def _patch_vulkan_shader_generator_cmake(
    whisper_source: Path, log_path: Path
) -> None:
    """Make ggml's ExternalProject reuse the exact parent MSVC toolchain."""
    cmake_file = (
        whisper_source / "ggml" / "src" / "ggml-vulkan" / "CMakeLists.txt"
    )
    if not cmake_file.is_file():
        raise RuntimeError(
            "No encontré el CMakeLists de ggml-vulkan en el submódulo whisper.cpp."
        )
    original = cmake_file.read_text(encoding="utf-8")
    if "SINTIA_VULKAN_SHADER_GEN_TOOLCHAIN" in original:
        _append_build_log(
            log_path,
            "PATCH CMAKE",
            "El subproyecto ya contiene la propagación explícita del toolchain MSVC.",
        )
        return

    marker = "    ExternalProject_Add(\n        vulkan-shaders-gen"
    replacement = (
        "    # Sintia: propagate the selected Visual Studio installation and toolchain.\n"
        "    set(SINTIA_VULKAN_SHADER_GEN_TOOLCHAIN\n"
        "        CMAKE_GENERATOR \"${CMAKE_GENERATOR}\"\n"
        "    )\n"
        "    if(CMAKE_GENERATOR_PLATFORM)\n"
        "        list(APPEND SINTIA_VULKAN_SHADER_GEN_TOOLCHAIN\n"
        "            CMAKE_GENERATOR_PLATFORM \"${CMAKE_GENERATOR_PLATFORM}\" )\n"
        "    endif()\n"
        "    if(CMAKE_GENERATOR_TOOLSET)\n"
        "        list(APPEND SINTIA_VULKAN_SHADER_GEN_TOOLCHAIN\n"
        "            CMAKE_GENERATOR_TOOLSET \"${CMAKE_GENERATOR_TOOLSET}\" )\n"
        "    endif()\n"
        "    if(CMAKE_GENERATOR_INSTANCE)\n"
        "        list(APPEND SINTIA_VULKAN_SHADER_GEN_TOOLCHAIN\n"
        "            CMAKE_GENERATOR_INSTANCE \"${CMAKE_GENERATOR_INSTANCE}\" )\n"
        "    endif()\n"
        "    ExternalProject_Add(\n"
        "        vulkan-shaders-gen\n"
        "        ${SINTIA_VULKAN_SHADER_GEN_TOOLCHAIN}"
    )
    if marker not in original:
        raise RuntimeError(
            "No pude localizar ExternalProject_Add(vulkan-shaders-gen); "
            "la versión de ggml cambió y no aplicaré un parche ambiguo."
        )
    patched = original.replace(marker, replacement, 1)
    cmake_args_marker = (
        "        CMAKE_ARGS -DCMAKE_INSTALL_PREFIX=${CMAKE_BINARY_DIR}/$<CONFIG>\n"
        "                   -DCMAKE_INSTALL_BINDIR=.\n"
        "                   -DCMAKE_BUILD_TYPE=$<CONFIG>\n"
    )
    cmake_args_replacement = (
        "        CMAKE_ARGS -DCMAKE_INSTALL_PREFIX=${CMAKE_BINARY_DIR}/$<CONFIG>\n"
        "                   -DCMAKE_INSTALL_BINDIR=.\n"
        "                   -DCMAKE_BUILD_TYPE=$<CONFIG>\n"
        "                   -DCMAKE_C_COMPILER:FILEPATH=${CMAKE_C_COMPILER}\n"
        "                   -DCMAKE_CXX_COMPILER:FILEPATH=${CMAKE_CXX_COMPILER}\n"
    )
    if cmake_args_marker not in patched:
        raise RuntimeError(
            "No pude localizar CMAKE_ARGS de vulkan-shaders-gen; "
            "no aplicaré un parche parcial."
        )
    patched = patched.replace(cmake_args_marker, cmake_args_replacement, 1)
    cmake_file.write_text(patched, encoding="utf-8", newline="\n")
    _append_build_log(
        log_path,
        "PATCH CMAKE APLICADO",
        "vulkan-shaders-gen recibirá generador, plataforma, toolset, "
        "instancia de Visual Studio y rutas explícitas de C/C++.",
    )


def _append_build_log(log_path: Path, title: str, output: str = "") -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8", errors="replace") as log:
        log.write("\n" + "=" * 78 + "\n")
        log.write(title.rstrip() + "\n")
        if output:
            log.write(output.rstrip() + "\n")
        log.flush()


def _run_build_step(
    command: list[str],
    *,
    log_path: Path,
    cwd: Path,
    environment: dict[str, str],
    label: str,
) -> subprocess.CompletedProcess[str]:
    """Run one build command and persist its complete output for diagnosis."""
    import shlex

    rendered = subprocess.list2cmdline(command) if os.name == "nt" else shlex.join(command)
    safe_environment = {
        key: environment[key]
        for key in (
            "GGML_VULKAN", "VULKAN_SDK", "CMAKE_GENERATOR",
            "CMAKE_GENERATOR_PLATFORM", "CMAKE_ARGS",
            "CMAKE_BUILD_PARALLEL_LEVEL",
        )
        if environment.get(key)
    }
    header = (
        f"PASO: {label}\nCOMANDO: {rendered}\nDIRECTORIO: {cwd}\n"
        f"VARIABLES DE COMPILACION: {safe_environment}"
    )
    _append_build_log(log_path, header)
    result = subprocess.run(
        command,
        check=False,
        cwd=cwd,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    output = (
        "[STDOUT]\n" + (result.stdout or "")
        + "\n[STDERR]\n" + (result.stderr or "")
        + f"\nCODIGO DE SALIDA: {result.returncode}"
    )
    _append_build_log(log_path, f"RESULTADO: {label}", output)
    if result.returncode:
        raise RuntimeError(
            f"{label} falló con código {result.returncode}. "
            f"Registro completo: {log_path}"
        )
    return result


def _vulkan_work_directory() -> Path:
    """Return a short build path on Windows to keep MSBuild paths below MAX_PATH."""
    configured = os.environ.get("SINTIA_VULKAN_BUILD_DIR", "").strip()
    if configured:
        return Path(configured).expanduser()
    if platform.system() == "Windows":
        drive = os.environ.get("SystemDrive", "C:")
        return Path(drive + r"\\SintiaBuild")
    return Path(__file__).resolve().parent / ".build" / "vulkan"


def _build_and_install_vulkan(
    git: str,
    vsdevcmd: Path | None = None,
    sdk: Path | None = None,
    log_path: Path | None = None,
) -> None:
    if log_path is None:
        log_path = Path(__file__).resolve().parent / "logs" / "vulkan-build.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(
        "Registro de compilación Whisper.cpp + Vulkan para Sintia\n"
        f"Plataforma: {platform.platform()}\nPython: {sys.version}\n",
        encoding="utf-8",
    )
    _append_build_log(
        log_path,
        f"INICIO DE COMPILACION: {platform.system()}",
        f"Fuente: {PYWHISPERCPP_SOURCE}\nVersión: {PYWHISPERCPP_TAG}",
    )

    # Windows' nested CMake/ExternalProject paths can exceed MAX_PATH when
    # the project lives under Documents or another deeply nested directory.
    # Keep the complete source/build tree at a short, configurable path.
    work = _vulkan_work_directory()
    work.mkdir(parents=True, exist_ok=True)
    source = work / "source"
    wheel_dir = work / "wheels"
    if source.exists():
        shutil.rmtree(source)
    if wheel_dir.exists():
        shutil.rmtree(wheel_dir)
    wheel_dir.mkdir(parents=True, exist_ok=True)

    environment = _build_environment(sdk)
    _run_build_step(
        [
            git, "clone", "--depth", "1", "--branch", PYWHISPERCPP_TAG,
            "--recurse-submodules", PYWHISPERCPP_SOURCE, str(source),
        ],
        log_path=log_path,
        cwd=work,
        environment=environment,
        label="Clonar pywhispercpp y submódulos",
    )

    # ggml's ExternalProject_Add otherwise redetects a generator for the
    # vulkan-shaders-gen sub-build. Forward the selected VS generator/platform.
    _patch_vulkan_shader_generator_cmake(source / "whisper.cpp", log_path)

    pip_args = [
        sys.executable, "-m", "pip", "wheel", "-v", "--no-cache-dir",
        "--no-deps", "--wheel-dir", str(wheel_dir), str(source),
    ]
    if os.name == "nt":
        if vsdevcmd is None:
            raise RuntimeError(
                f"No encontré VsDevCmd.bat para compilar con MSVC. Registro: {log_path}"
            )
        build_script = work / "build-whisper.bat"
        build_script.write_text(
            "@echo off\r\n"
            "set PYTHONUTF8=1\r\n"
            "set PYTHONIOENCODING=utf-8\r\n"
            f'call "{vsdevcmd}" -arch=x64 -host_arch=x64\r\n'
            "if errorlevel 1 exit /b %errorlevel%\r\n"
            + subprocess.list2cmdline(pip_args)
            + "\r\n",
            encoding="ascii",
        )
        _append_build_log(
            log_path,
            "SCRIPT build-whisper.bat",
            build_script.read_text(encoding="ascii"),
        )
        _run_build_step(
            [
                os.environ.get("COMSPEC", "cmd.exe"),
                "/d", "/c", str(build_script),
            ],
            log_path=log_path,
            cwd=source,
            environment=environment,
            label="Compilar wheel con MSVC y Vulkan",
        )
    else:
        _run_build_step(
            pip_args,
            log_path=log_path,
            cwd=source,
            environment=environment,
            label="Compilar wheel con CMake y Vulkan",
        )

    wheels = list(wheel_dir.glob("pywhispercpp*.whl"))
    if len(wheels) != 1:
        raise RuntimeError(
            f"La compilación no produjo exactamente un wheel. Registro: {log_path}"
        )
    _run_build_step(
        [
            sys.executable, "-m", "pip", "install",
            "--force-reinstall", "--no-deps", str(wheels[0]),
        ],
        log_path=log_path,
        cwd=work,
        environment=environment,
        label="Instalar wheel Vulkan compilado",
    )
    _append_build_log(log_path, "FIN", "Compilación e instalación completadas.")

def _set_auto_mode(env_file: Path) -> bool:
    update_env_file(env_file, {"SINTIA_ASR_USE_GPU": "auto"})
    return True


def _set_cpu_mode(env_file: Path) -> bool:
    update_env_file(env_file, {"SINTIA_ASR_USE_GPU": "0"})
    return True


def _report_cpu_fallback(env_file: Path, reason: str) -> None:
    try:
        _set_cpu_mode(env_file)
        config_note = 'Configuración guardada: SINTIA_ASR_USE_GPU="0".'
    except OSError as error:
        config_note = f"No pude guardar el modo CPU en la configuración ({error})."
    print(
        f"Vulkan no está disponible para Whisper. {config_note} "
        f"Se continuará con CPU. Motivo: {reason}",
        file=sys.stderr,
        flush=True,
    )


def prepare_gpu(env_file: Path, offline: bool = False, no_system_packages: bool = False) -> int:
    system = platform.system()
    if system not in {"Windows", "Linux"}:
        _report_cpu_fallback(env_file, f"el sistema {system} no está soportado por este instalador")
        return 0
    try:
        devices = gpu_inventory()
    except (OSError, RuntimeError) as error:
        _report_cpu_fallback(env_file, f"falló la detección de adaptadores: {error}")
        return 0
    if not devices:
        _report_cpu_fallback(env_file, "no se detectó ningún adaptador gráfico compatible")
        return 0
    print("Adaptador gráfico detectado: " + ", ".join(devices))
    installed_backends = _installed_gpu_backends()
    if installed_backends:
        print("Backend GPU compilado y reconocido por Whisper: " + ", ".join(installed_backends) + ".")
        try:
            _set_auto_mode(env_file)
            print(
                'Whisper quedó en modo GPU automático. La inicialización efectiva '
                'se confirmará al cargar el modelo.'
            )
        except OSError as error:
            _report_cpu_fallback(env_file, f"no pude guardar el modo GPU automático: {error}")
        return 0
    if offline:
        _report_cpu_fallback(env_file, "el instalador está en modo offline y no puede preparar Vulkan")
        return 0
    if not _confirm_install():
        _report_cpu_fallback(env_file, "se omitió la instalación opcional de herramientas GPU")
        return 0

    try:
        if system == "Windows":
            vsdevcmd, sdk, git = _ensure_windows_toolchain()
            print("Compilando Whisper con Vulkan…")
            _build_and_install_vulkan(git, vsdevcmd, sdk)
        else:
            git = _ensure_linux_toolchain(no_system_packages)
            print("Compilando Whisper con Vulkan…")
            _build_and_install_vulkan(git)
        module_dir = _module_directory()
        if not _has_gpu_backend(module_dir):
            raise RuntimeError("El wheel instalado no contiene el backend Vulkan.")
        _set_auto_mode(env_file)
        print("Backend Vulkan compilado e instalado correctamente.")
        print(
            'Whisper quedó en modo GPU automático. La inicialización efectiva '
            'se confirmará al cargar el modelo.'
        )
        print("La calibración de velocidad sigue disponible con --pc -p.")
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        _report_cpu_fallback(env_file, str(error))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prepara aceleración Vulkan opcional para Whisper.")
    parser.add_argument("--env-file", required=True, type=Path, help="configuración local de Sintia")
    parser.add_argument("--offline", action="store_true", help="no descargar ni instalar herramientas")
    parser.add_argument(
        "--no-system-packages",
        action="store_true",
        help="en Linux no instalar paquetes del sistema",
    )
    args = parser.parse_args(argv)
    return prepare_gpu(args.env_file, args.offline, args.no_system_packages)


if __name__ == "__main__":
    raise SystemExit(main())

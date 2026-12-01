"""Prepare a Vulkan build of Whisper automatically on supported desktop systems."""

from __future__ import annotations

import argparse
import importlib.util
import os
import platform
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
        if vulkan_sdk is None:
            raise RuntimeError("No encontré la ruta del Vulkan SDK.")
        environment["VULKAN_SDK"] = str(vulkan_sdk)
        cl = _msvc_cl_without_spaces()
        if cl is not None:
            environment["CC"] = str(cl)
            environment["CXX"] = str(cl)
        else:
            environment["CC"] = "cl"
            environment["CXX"] = "cl"
        environment["PATH"] = os.pathsep.join(
            [str(vulkan_sdk / "Bin"), environment.get("PATH", "")]
        )
    return environment


def _build_and_install_vulkan(git: str, vsdevcmd: Path | None = None, sdk: Path | None = None) -> None:
    with tempfile.TemporaryDirectory(prefix="sv", dir=tempfile.gettempdir()) as temporary:
        work = Path(temporary)
        source = work / "p"
        wheel_dir = work / "w"
        wheel_dir.mkdir()
        environment = _build_environment(sdk)
        if os.name == "nt":
            environment["CMAKE_GENERATOR"] = "Visual Studio 17 2022"
            environment["CMAKE_C_COMPILER"] = "cl"
            environment["CMAKE_CXX_COMPILER"] = "cl"
        subprocess.run(
            [
                git,
                "clone",
                "--depth",
                "1",
                "--branch",
                PYWHISPERCPP_TAG,
                "--recurse-submodules",
                PYWHISPERCPP_SOURCE,
                str(source),
            ],
            check=True,
            env=environment,
        )
        if os.name == "nt":
            vulkan_cmake = (
                source
                / "whisper.cpp"
                / "ggml"
                / "src"
                / "ggml-vulkan"
                / "CMakeLists.txt"
            )
            cmake_text = vulkan_cmake.read_text(encoding="utf-8")
            cl = _msvc_cl_without_spaces()
            cl_value = cl.as_posix() if cl is not None else "cl"
            cmake_text = cmake_text.replace(
                "        CMAKE_ARGS -DCMAKE_INSTALL_PREFIX=${CMAKE_BINARY_DIR}/$<CONFIG>",
                "        CMAKE_GENERATOR \"Visual Studio 17 2022\"\n"
                f'        CMAKE_ARGS -DCMAKE_C_COMPILER="{cl_value}"\n'
                f'                   -DCMAKE_CXX_COMPILER="{cl_value}"\n'
                "                   -DCMAKE_INSTALL_PREFIX=${CMAKE_BINARY_DIR}/$<CONFIG>",
                1,
            )
            vulkan_cmake.write_text(cmake_text, encoding="utf-8")
        pip_args = [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            "--no-cache-dir",
            "--no-deps",
            "--wheel-dir",
            str(wheel_dir),
            str(source),
        ]
        if os.name == "nt":
            if vsdevcmd is None:
                raise RuntimeError("No encontré VsDevCmd.bat para compilar con MSVC.")
            build_script = work / "build-whisper.bat"
            build_script.write_text(
                "@echo off\r\n"
                f'call "{vsdevcmd}" -arch=x64 -host_arch=x64\r\n'
                "if errorlevel 1 exit /b %errorlevel%\r\n"
                + subprocess.list2cmdline(pip_args)
                + "\r\n",
                encoding="ascii",
            )
            subprocess.run(
                [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", str(build_script)],
                check=True,
                cwd=source,
                env=environment,
            )
        else:
            subprocess.run(
                pip_args,
                check=True,
                cwd=source,
                env=environment,
            )
        wheels = list(wheel_dir.glob("pywhispercpp*.whl"))
        if len(wheels) != 1:
            raise RuntimeError("La compilación no produjo exactamente un wheel.")
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--force-reinstall",
                "--no-deps",
                str(wheels[0]),
            ],
            check=True,
        )


def _set_auto_mode(env_file: Path) -> bool:
    update_env_file(env_file, {"SINTIA_ASR_USE_GPU": "auto"})
    return True


def prepare_gpu(env_file: Path, offline: bool = False, no_system_packages: bool = False) -> int:
    system = platform.system()
    if system not in {"Windows", "Linux"}:
        print(f"GPU para Whisper no está configurada en {system}; seguiré con CPU.")
        return 0
    try:
        devices = gpu_inventory()
    except (OSError, RuntimeError) as error:
        print(f"No pude detectar GPU ({error}); Whisper seguirá usando CPU.", file=sys.stderr)
        return 0
    if not devices:
        print("No detecté una GPU compatible; Whisper seguirá usando CPU.")
        return 0
    print("GPU detectada: " + ", ".join(devices))
    installed_backends = _installed_gpu_backends()
    if installed_backends:
        print("Whisper ya tiene backend GPU (" + ", ".join(installed_backends) + ").")
        try:
            _set_auto_mode(env_file)
            print("Whisper quedó en modo GPU automático.")
        except OSError as error:
            print(f"No pude actualizar la configuración local ({error}).", file=sys.stderr)
        return 0
    if offline:
        print("Modo offline: no puedo descargar el backend Vulkan; seguiré con CPU.")
        return 0
    if not _confirm_install():
        print("No se instalarán herramientas GPU; Whisper seguirá usando CPU.")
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
        print("Whisper quedó en modo GPU automático.")
        print("Backend Vulkan instalado. La calibración de velocidad sigue disponible con --pc -p.")
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print(
            f"No pude habilitar Vulkan ({error}); continuaré con Whisper en CPU.",
            file=sys.stderr,
        )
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

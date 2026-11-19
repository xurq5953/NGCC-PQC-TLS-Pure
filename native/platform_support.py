"""Host ABI and local build bindings shared by native build and runtime code."""

from __future__ import annotations

import hashlib
import json
import platform
import re
import shlex
import struct
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECT_ID = "75254d37-4d73-4381-a770-e906c23fa76c"
IS_MACOS = platform.system() == "Darwin"
LOCAL = ROOT / ".runtime/macos"
WSL_LOCAL = ROOT / ".runtime/wsl"
WSL_BINDING = ROOT / ".plan/repo_binding.local.json"
WSL_DATA = Path.home() / ".local/state/ngcc-pure"
WSL_REPO_ALIAS = WSL_DATA / "repo"
WSL_WEB_PORT, WSL_API_PORT, WSL_REDIS_PORT = 19538, 20989, 16389
WSL_TLS_PORT_OFFSET = 21000


def architecture() -> str:
    machine = platform.machine().lower()
    if machine in {"arm64", "aarch64"}:
        return "arm64"
    if machine in {"x86_64", "amd64"}:
        return "x86_64"
    raise RuntimeError(f"Unsupported native architecture: {machine}")


def require_native_host() -> None:
    if platform.system() not in {"Linux", "Darwin"}:
        raise RuntimeError("Use WSL/Linux or native macOS for C builds")
    if IS_MACOS and architecture() != "arm64":
        raise RuntimeError("Run an ARM64 Python/terminal on Apple Silicon; Rosetta is not supported")
    if IS_MACOS:
        translated = subprocess.run(["/usr/sbin/sysctl", "-in", "sysctl.proc_translated"], capture_output=True, text=True, check=False)
        if translated.stdout.strip() == "1":
            raise RuntimeError("Rosetta translation is not a native Apple Silicon measurement")


def assert_native_binary(path: Path) -> None:
    if not IS_MACOS:
        return
    with path.open("rb") as stream:
        header = stream.read(8)
        if len(header) == 8 and struct.unpack("<II", header) == (0xFEEDFACF, 0x0100000C):
            return
        if len(header) == 8 and struct.unpack(">I", header[:4])[0] in {0xCAFEBABE, 0xCAFEBABF}:
            count = struct.unpack(">I", header[4:])[0]
            width = 32 if header[:4] == bytes.fromhex("cafebabf") else 20
            for _ in range(min(count, 64)):
                entry = stream.read(width)
                if len(entry) == width and struct.unpack(">I", entry[:4])[0] == 0x0100000C:
                    return
    raise RuntimeError(f"Expected a native macOS ARM64 Mach-O binary: {path}")


def is_pure_wsl() -> bool:
    return platform.system() == "Linux" and (WSL_LOCAL / "environment.lock.json").is_file()


def environment_lock() -> Path:
    if IS_MACOS:
        return LOCAL / "environment.lock.json"
    return (WSL_LOCAL if is_pure_wsl() else ROOT / ".plan") / "environment.lock.json"


def wsl_abi_path(source_abi: str) -> bytes:
    """Use a local alias of equal byte length so ELF offsets and strings stay intact."""
    path = str(WSL_REPO_ALIAS).encode()
    padding = len(source_abi.encode()) - len(path)
    if padding < 0:
        raise RuntimeError("The pure WSL path alias exceeds the packaged ABI path length")
    return b"/" * padding + path


def artifact_matches(path: Path, expected: str) -> bool:
    """Verify native builds and byte-for-byte reversible WSL relocations."""
    data = path.read_bytes()
    actual = hashlib.sha256(data).hexdigest()
    if actual == expected:
        return True
    if not is_pure_wsl() or not path.is_relative_to(ROOT):
        return False
    relocation = json.loads(environment_lock().read_bytes()).get("runtime_relocation")
    relative = path.relative_to(ROOT).as_posix()
    if not relocation or relocation["installed_sha256"].get(relative) != actual or WSL_REPO_ALIAS.resolve() != ROOT:
        return False
    source = relocation["source_abi"]
    original = data.replace(wsl_abi_path(source), source.encode())
    return hashlib.sha256(original).hexdigest() == expected


def data_root() -> Path:
    if is_pure_wsl():
        return WSL_DATA
    if IS_MACOS:
        # Keep Unix-domain socket paths below Darwin's 104-byte sun_path limit.
        return Path.home() / ".ngcc-pqfin" / (PROJECT_ID[:8] + "-pure")
    return Path("/home/xurq/.local/state/ngcc-pqfin") / PROJECT_ID


def cache_root() -> Path:
    if is_pure_wsl():
        return Path.home() / ".cache/ngcc-pure"
    if IS_MACOS:
        return Path.home() / "Library/Caches/ngcc-pqfin" / (PROJECT_ID + "-pure")
    return Path("/home/xurq/.cache/ngcc-pqfin") / PROJECT_ID


def library_name(name: str, version: int | None = None) -> str:
    if IS_MACOS:
        return f"lib{name}{'.' + str(version) if version else ''}.dylib"
    return f"lib{name}.so{'.' + str(version) if version else ''}"


def provider_filename() -> str:
    return "oqsprovider.dylib" if IS_MACOS else "oqsprovider.so"


def openssl_target() -> str:
    if IS_MACOS:
        return "darwin64-arm64-cc"
    return "linux-aarch64" if architecture() == "arm64" else "linux-x86_64"


def reference_flags() -> list[str]:
    if IS_MACOS:
        return ["-arch", "arm64", "-fno-vectorize", "-fno-slp-vectorize"]
    return ["-march=armv8-a", "-mtune=generic"] if architecture() == "arm64" else ["-march=x86-64", "-mno-avx", "-mno-avx2", "-mno-aes", "-mno-pclmul"]


def native_command(command: list[str]) -> list[str]:
    """Translate reviewed scalar-C recipes to the host compiler/linker ABI.

    Project plugin filenames may retain .so: dlopen accepts Mach-O files with
    that extension. Dependency libraries use their actual .dylib install names.
    """
    if not IS_MACOS:
        return command
    args = list(map(str, command))
    if not args:
        return args
    compiler = Path(args[0]).name in {"cc", "gcc", "clang", "c++", "g++", "clang++"}
    if compiler:
        args[0] = "clang++" if "+" in args[0] else "clang"
    result = []
    for arg in args:
        if arg.startswith(("-march=", "-mtune=", "-mno-", "-mavx", "-msse", "-maes", "-mpclmul", "-mbmi")) or arg in {"-m64", "-mno-red-zone", "-ldl", "-lrt"}:
            continue
        if arg in {"-fno-tree-vectorize", "-fno-tree-slp-vectorize"}:
            arg = {"-fno-tree-vectorize": "-fno-vectorize", "-fno-tree-slp-vectorize": "-fno-slp-vectorize"}[arg]
        elif arg == "-D_AMD64_":
            # Frost's unmodified reference config has an ARM platform selector;
            # word sizes come from the C types, not an x86 instruction path.
            arg = "-D_ARM_"
        elif arg == "-shared":
            arg = "-dynamiclib"
        elif arg in {"-Wl,-z,defs", "-Wl,-z,noexecstack", "-Wl,--no-as-needed", "-Wl,--start-group", "-Wl,--end-group", "-Wl,-Bsymbolic", "-Wl,--no-undefined"}:
            continue
        elif arg == "-Wl,--gc-sections":
            arg = "-Wl,-dead_strip"
        elif arg.startswith("-Wl,--version-script="):
            path = Path(arg.split("=", 1)[1])
            text = path.read_text()
            match = re.search(r"global:\s*(.*?)\s*local:", text, re.S)
            symbols = re.findall(r"\b[A-Za-z_][A-Za-z_0-9]*\b", match[1]) if match else []
            if not symbols:
                raise RuntimeError(f"Unsupported export map: {path}")
            result.extend("-Wl,-exported_symbol,_" + symbol for symbol in symbols)
            continue
        elif arg.startswith("-Wl,--wrap="):
            raise RuntimeError("Use the Mach-O test interposer target for RNG fault injection")
        elif arg.startswith(("-DCMAKE_C_FLAGS=", "-DCMAKE_CXX_FLAGS=", "--with-cc-opt=")):
            key, flags = arg.split("=", 1)
            arg = key + "=" + shlex.join(native_command(["cc", *shlex.split(flags)])[1:])
        result.append(arg)
    if compiler:
        result[1:1] = ["-arch", "arm64", "-D_DARWIN_C_SOURCE"]
    return result


def cmake_exports(target: str, export: Path) -> str:
    if IS_MACOS:
        match = re.search(r"global:\s*(.*?)\s*local:", export.read_text(), re.S)
        if match is None:
            raise RuntimeError("Unsupported module export map")
        names = re.findall(r"\b[A-Za-z_][A-Za-z_0-9]*\b", match[1])
        return f"target_link_options({target} PRIVATE " + " ".join(f'"-Wl,-exported_symbol,_{name}"' for name in names) + ")"
    return f'target_link_options({target} PRIVATE "-Wl,-z,defs" "-Wl,--version-script={export}")'


def target_definition() -> str:
    return "TARGET_ARM64" if IS_MACOS or architecture() == "arm64" else "TARGET_AMD64"


def loader_environment(environment: dict[str, str], library_path: Path | None = None, preload: Path | None = None) -> dict[str, str]:
    result = dict(environment)
    if library_path is not None:
        result["DYLD_LIBRARY_PATH" if IS_MACOS else "LD_LIBRARY_PATH"] = str(library_path)
    if preload is not None:
        result["DYLD_INSERT_LIBRARIES" if IS_MACOS else "LD_PRELOAD"] = str(preload)
    return result


def linkage(path: Path, *, env: dict | None = None) -> str:
    return subprocess.check_output(["otool", "-L", str(path)] if IS_MACOS else ["ldd", str(path)], env=env, text=True)


def require_linkage(output: str, prefix: Path, names: tuple[str, ...]) -> None:
    for name in names:
        actual = name
        if IS_MACOS:
            actual = re.sub(r"\.so(?:\.(\d+))?$", lambda m: ("." + m[1] if m[1] else "") + ".dylib", name)
        expected = prefix / "lib" / actual
        if IS_MACOS:
            matches = []
            for line in output.splitlines()[1:]:
                dependency = line.strip().split(" (", 1)[0]
                candidate = prefix / "lib" / dependency.removeprefix("@rpath/") if dependency.startswith("@rpath/") else Path(dependency)
                if candidate.is_absolute() and candidate.is_file() and candidate.resolve() == expected.resolve():
                    matches.append(candidate)
            if matches:
                continue
        elif str(expected) in output:
            continue
        raise RuntimeError(f"Native binary does not link the selected private {actual}")


def save_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".pending")
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(path)

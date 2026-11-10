"""Subprocess facade for build recipes, preserving actual host argv in logs.

Only compiler/configure argv and ELF inspection commands are adapted. Native
runtime process supervision continues to use the standard subprocess module.
"""

from __future__ import annotations

import subprocess as _subprocess
from typing import Any

from native.platform_support import IS_MACOS, native_command


def __getattr__(name: str) -> Any:
    return getattr(_subprocess, name)


def _command(args: list[str]) -> list[str]:
    if IS_MACOS and args:
        if args[0] == "nm" and "-D" in args:
            return ["nm", "-gU", args[-1]]
        if args[0] == "readelf" and "-d" in args:
            return ["otool", "-L", args[-1]]
        if args[0] == "ldd":
            return ["otool", "-L", *args[1:]]
    return native_command(args)


def run(args: list[str], *positional: Any, **kwargs: Any) -> _subprocess.CompletedProcess:
    command = _command(args)
    result = _subprocess.run(command, *positional, **kwargs)
    # Recipes store this same list in provenance after run() returns.
    args[:] = command
    if IS_MACOS and command[:2] == ["nm", "-gU"] and result.stdout:
        if isinstance(result.stdout, str):
            result.stdout = "\n".join(line.rsplit(" _", 1)[0] + " " + line.rsplit(" _", 1)[1] if " _" in line else line for line in result.stdout.splitlines()) + "\n"
        else:
            result.stdout = result.stdout.replace(b" _", b" ")
    return result


def check_output(args: list[str], *positional: Any, **kwargs: Any) -> Any:
    if "stdout" in kwargs:
        raise ValueError("stdout argument not allowed")
    return run(args, *positional, stdout=_subprocess.PIPE, check=True, **kwargs).stdout

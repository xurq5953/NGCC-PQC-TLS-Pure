"""A blocking socket stream backed by libhitls_tls for the experiment transport."""

from __future__ import annotations

import ctypes as c
import io
import os
import socket
import struct
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / ".runtime/tls-hitls"
LIB = RUNTIME / "install/lib"
CIPHERS = {"TLS_AES_128_GCM_SHA256": 0x1301, "TLS_AES_256_GCM_SHA384": 0x1302}


class Facts(c.Structure):
    _fields_ = [(name, c.c_uint16) for name in ("protocol", "group", "signature", "cipher")] + [("reused", c.c_int), ("leaf", c.c_uint8 * 32)]


class TLSError(OSError):
    pass


def checked(status: int, operation: str) -> None:
    if status != 0:
        raise TLSError(f"openHiTLS {operation} failed (0x{status & 0xFFFFFFFF:08x})")


@lru_cache(maxsize=1)
def library() -> c.CDLL:
    lib = c.CDLL(str(LIB / "libngcc_hitls_socket.so"))
    u32ptr = c.POINTER(c.c_uint32)
    lib.ngcc_hitls_init.argtypes = [c.c_char_p]
    lib.ngcc_hitls_connect.argtypes = [c.c_int, c.c_int, c.c_uint16, c.c_uint16, c.c_uint16, *([c.c_char_p] * 4), c.POINTER(c.c_void_p), c.POINTER(Facts)]
    for fn in (lib.ngcc_hitls_read, lib.ngcc_hitls_write):
        fn.argtypes = [c.c_void_p, c.c_void_p, c.c_uint32, u32ptr]
    lib.ngcc_hitls_close.argtypes = [c.c_void_p]
    lib.ngcc_hitls_close.restype = None
    checked(lib.ngcc_hitls_init(os.fsencode(LIB / "libngcc_provider.so")), "provider initialization")
    return lib


class TLSStream(io.RawIOBase):
    def __init__(self, sock: socket.socket, row: dict, *, server: bool, ca: Path | None = None, timeout_s: int = 120) -> None:
        super().__init__()
        self.handle = c.c_void_p()
        self.facts = Facts()
        self.lib = library()
        # Python socket timeouts set O_NONBLOCK, while openHiTLS expects a
        # blocking TCP fd. Bound each underlying syscall instead.
        sock.setblocking(True)
        for option in (socket.SO_SNDTIMEO, socket.SO_RCVTIMEO):
            sock.setsockopt(socket.SOL_SOCKET, option, struct.pack("@ll", timeout_s, 0))
        group, scheme = row["group_code_point"], row["signature_code_point"]
        cipher = CIPHERS[row.get("cipher", "TLS_AES_256_GCM_SHA384")]
        status = self.lib.ngcc_hitls_connect(
            sock.fileno(),
            server,
            group,
            scheme,
            cipher,
            os.fsencode(ca) if ca else None,
            os.fsencode(row["certificate"]) if server else None,
            os.fsencode(row["private_key"]) if server else None,
            b"localhost",
            c.byref(self.handle),
            c.byref(self.facts),
        )
        checked(status, "handshake / peer verification")
        if (self.facts.protocol, self.facts.group, self.facts.signature, self.facts.cipher, self.facts.reused) != (0x0304, group, scheme, cipher, 0):
            self.close()
            raise TLSError("openHiTLS negotiated a different protocol, group, signature, cipher or resumption state")

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: bytearray) -> int:
        if not buffer:
            return 0
        n = c.c_uint32()
        checked(self.lib.ngcc_hitls_read(self.handle, (c.c_char * len(buffer)).from_buffer(buffer), len(buffer), c.byref(n)), "read")
        return n.value

    def send(self, data: bytes) -> None:
        for i in range(0, len(data), 16384):
            part = data[i : i + 16384]
            while part:
                n = c.c_uint32()
                checked(self.lib.ngcc_hitls_write(self.handle, part, len(part), c.byref(n)), "write")
                if not n.value:
                    raise TLSError("openHiTLS wrote zero bytes")
                part = part[n.value :]

    def close(self) -> None:
        if self.handle:
            self.lib.ngcc_hitls_close(self.handle)
            self.handle = c.c_void_p()
        super().close()

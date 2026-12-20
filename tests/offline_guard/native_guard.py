"""Prevent native test workers from creating internet sockets on Linux."""

import ctypes
import errno
import platform
import socket
import sys


class SockFilter(ctypes.Structure):
    _fields_ = [
        ("code", ctypes.c_ushort), ("jt", ctypes.c_ubyte),
        ("jf", ctypes.c_ubyte), ("k", ctypes.c_uint),
    ]


class SockFprog(ctypes.Structure):
    _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(SockFilter))]


def install():
    """Install an inherited seccomp filter before Python or Rust starts threads.

    This is test infrastructure, not an application sandbox. Python patches alone
    cannot catch networking from dbt's native extension. Filtering socket creation
    covers its native IPv4/IPv6 clients without restricting local Unix sockets.
    Other platforms retain the Python guard in sitecustomize.py.
    """
    if sys.platform != "linux":
        return
    architectures = {
        "x86_64": (0xC000003E, 41, 53),
        "amd64": (0xC000003E, 41, 53),
        "aarch64": (0xC00000B7, 198, 199),
        "arm64": (0xC00000B7, 198, 199),
    }
    machine = platform.machine().lower()
    if machine not in architectures:
        raise RuntimeError(f"Native offline guard does not support Linux architecture {machine}")
    architecture, socket_call, socketpair_call = architectures[machine]

    # seccomp_data offsets: syscall number 0, audit architecture 4, first arg 16.
    # Instructions are classic BPF: LD W ABS, JMP JEQ/JSET K, and RET K.
    instructions = [
        (0x20, 0, 0, 4),
        (0x15, 1, 0, architecture),
        (0x06, 0, 0, 0x80000000),  # SECCOMP_RET_KILL_PROCESS on ABI mismatch.
        (0x20, 0, 0, 0),
    ]
    if architecture == 0xC000003E:
        # x32 shares the x86_64 audit architecture but has different syscall IDs.
        instructions.extend([(0x45, 0, 1, 0x40000000), (0x06, 0, 0, 0x80000000)])
    instructions.extend([
        (0x15, 1, 0, socket_call),
        (0x15, 0, 4, socketpair_call),
        (0x20, 0, 0, 16),
        (0x15, 1, 0, socket.AF_INET),
        (0x15, 0, 1, socket.AF_INET6),
        (0x06, 0, 0, 0x00050000 | errno.EACCES),  # SECCOMP_RET_ERRNO.
        (0x06, 0, 0, 0x7FFF0000),  # SECCOMP_RET_ALLOW.
    ])
    program = (SockFilter * len(instructions))(*(SockFilter(*entry) for entry in instructions))
    descriptor = SockFprog(len(program), program)
    libc = ctypes.CDLL(None, use_errno=True)
    # no_new_privs is required for an unprivileged process to install seccomp.
    if libc.prctl(38, 1, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "Could not set no_new_privs for offline tests")
    if libc.prctl(22, 2, ctypes.byref(descriptor), 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "Could not install native offline test guard")

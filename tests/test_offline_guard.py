import os
import socket
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from support import offline_environment


class OfflineGuardTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="dbt-offline-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.env = {**os.environ, **offline_environment(self.root)}

    def guarded(self, source):
        return subprocess.run(
            [sys.executable, "-c", textwrap.dedent(source)], env=self.env,
            capture_output=True, encoding="utf-8", check=False, timeout=30,
        )

    def test_python_network_attempts_are_blocked_and_recorded(self):
        result = self.guarded('''
            import socket
            try:
                socket.create_connection(("192.0.2.1", 443))
            except RuntimeError as error:
                assert "Offline test forbids" in str(error)
            else:
                raise AssertionError("Python network guard was not installed")
        ''')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("network or credential discovery attempted", (self.root / "offline-attempts.txt").read_text())

    @unittest.skipUnless(hasattr(socket, "AF_UNIX"), "Unix sockets are unavailable")
    def test_local_unix_connections_are_allowed(self):
        result = self.guarded('''
            import os
            import socket
            from pathlib import Path
            path = Path(os.environ["DBT_RUN_MACRO_TEST_ATTEMPTS"]).with_name("local.sock")
            with socket.socket(socket.AF_UNIX) as server, socket.socket(socket.AF_UNIX) as client:
                server.bind(str(path))
                server.listen(1)
                client.connect(str(path))
                peer, _ = server.accept()
                peer.close()
        ''')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / "offline-attempts.txt").exists())

    @unittest.skipUnless(sys.platform == "linux", "Native offline enforcement uses Linux seccomp")
    def test_native_internet_sockets_are_blocked_and_guard_survives_exec(self):
        probe = textwrap.dedent('''
            import ctypes
            import errno
            import os
            import platform
            import socket

            libc = ctypes.CDLL(None, use_errno=True)
            libc.socket.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
            libc.socket.restype = ctypes.c_int
            libc.syscall.restype = ctypes.c_long
            number = {"x86_64": 41, "amd64": 41, "aarch64": 198, "arm64": 198}[platform.machine().lower()]
            for family in (socket.AF_INET, socket.AF_INET6):
                # libc and direct syscalls bypass the Python socket patches.
                for create in (
                    lambda: libc.socket(family, socket.SOCK_STREAM, 0),
                    lambda: libc.syscall(number, family, socket.SOCK_DGRAM, 0),
                ):
                    ctypes.set_errno(0)
                    descriptor = create()
                    assert descriptor == -1, descriptor
                    assert ctypes.get_errno() == errno.EACCES, ctypes.get_errno()
            descriptor = libc.socket(socket.AF_UNIX, socket.SOCK_STREAM, 0)
            assert descriptor >= 0, ctypes.get_errno()
            os.close(descriptor)
        ''')
        source = f'''
            import os
            import subprocess
            import sys
            probe = {probe!r}
            exec(probe)
            environment = os.environ.copy()
            environment.pop("DBT_RUN_MACRO_TEST_OFFLINE", None)
            environment.pop("PYTHONPATH", None)
            # Even an exec with no sitecustomize retains the kernel filter.
            subprocess.run([sys.executable, "-S", "-c", probe], env=environment, check=True)
        '''
        result = self.guarded(source)
        self.assertEqual(result.returncode, 0, result.stderr)

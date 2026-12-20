"""Test-only guards inherited by workers; compilation must stay offline."""

import os
import sys

if os.environ.get("DBT_RUN_MACRO_TEST_OFFLINE") == "1":
    import socket

    try:
        from native_guard import install

        install()
    except Exception as exc:
        # Python otherwise only prints sitecustomize errors and carries on.
        sys.stderr.write(f"Could not enforce native offline tests: {exc}\n")
        os._exit(70)

    def blocked(*args, **kwargs):
        path = os.environ.get("DBT_RUN_MACRO_TEST_ATTEMPTS")
        if path:
            with open(path, "a", encoding="utf-8") as stream:
                stream.write("network or credential discovery attempted\n")
        raise RuntimeError("Offline test forbids network access and credential discovery")

    def guard_connection(method):
        def guarded(connection, *args, **kwargs):
            if connection.family in (socket.AF_INET, socket.AF_INET6):
                return blocked(*args, **kwargs)
            return method(connection, *args, **kwargs)
        return guarded

    socket.socket.connect = guard_connection(socket.socket.connect)
    socket.socket.connect_ex = guard_connection(socket.socket.connect_ex)
    socket.create_connection = blocked
    socket.getaddrinfo = blocked
    try:
        import google.auth
    except ModuleNotFoundError:
        # The v2 engine does not require the Python Google authentication stack.
        pass
    else:
        google.auth.default = blocked

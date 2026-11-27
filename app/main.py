import ctypes
import socket
import sys
import threading
import time

import winreg


_MUTEX_NAME = r"Local\MusicaKirisame.SingleInstance"
_PORT_VALUE = "InstancePort"
_IPC_HEADER = b"Musica/1\n"


def _hide_console_for_uri():
    if not any(
        argument.lower().startswith("musica://")
        for argument in sys.argv[1:]
    ):
        return
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetConsoleWindow.argtypes = []
    kernel32.GetConsoleWindow.restype = ctypes.c_void_p
    console = kernel32.GetConsoleWindow()
    if not console:
        return
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.ShowWindow.restype = ctypes.c_bool
    user32.ShowWindow(console, 0)


def _read_instance_port():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Musica") as key:
            port, _ = winreg.QueryValueEx(key, _PORT_VALUE)
            return int(port)
    except (FileNotFoundError, ValueError):
        return None


def _forward_to_existing(uri):
    payload = _IPC_HEADER + (uri or "").encode("utf-8") + b"\n"
    for _ in range(40):
        port = _read_instance_port()
        if port:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.25) as client:
                    client.sendall(payload)
                    client.shutdown(socket.SHUT_WR)
                    if client.recv(3) == b"OK\n":
                        return True
            except OSError:
                pass
        time.sleep(0.1)
    return False


def _acquire_instance(uri):
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_bool
    mutex = kernel32.CreateMutexW(None, False, _MUTEX_NAME)
    if not mutex:
        raise OSError(ctypes.get_last_error(), "Could not create the Musica instance mutex.")
    if ctypes.get_last_error() == 183:
        forwarded = _forward_to_existing(uri)
        kernel32.CloseHandle(mutex)
        if not forwarded:
            raise RuntimeError("The running Musica instance could not be contacted.")
        return None

    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Musica") as key:
        winreg.SetValueEx(key, _PORT_VALUE, 0, winreg.REG_DWORD, listener.getsockname()[1])
    return kernel32, mutex, listener, listener.getsockname()[1]


def _serve_instance_requests(listener, application):
    while True:
        try:
            connection, _address = listener.accept()
        except OSError:
            return
        with connection:
            chunks = []
            while True:
                chunk = connection.recv(4096)
                if not chunk or b"\n" in chunk:
                    chunks.append(chunk)
                    break
                chunks.append(chunk)
            payload = b"".join(chunks)
            if not payload.startswith(_IPC_HEADER):
                connection.sendall(b"NO\n")
                continue
            uri = payload[len(_IPC_HEADER):].decode("utf-8", errors="replace").strip()
            connection.sendall(b"OK\n")
        if application.closed:
            return
        application.root.after(0, application.receive_launch_uri, uri)


def _release_instance(kernel32, mutex, listener, port):
    listener.close()
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Musica",
            0,
            winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE,
        ) as key:
            stored_port, _ = winreg.QueryValueEx(key, _PORT_VALUE)
            if int(stored_port) == port:
                winreg.DeleteValue(key, _PORT_VALUE)
    except (FileNotFoundError, PermissionError):
        pass
    finally:
        kernel32.CloseHandle(mutex)


def main():
    _hide_console_for_uri()
    uri = next(
        (argument for argument in sys.argv[1:] if argument.lower().startswith("musica://")),
        None,
    )
    instance = _acquire_instance(uri)
    if instance is None:
        return
    kernel32, mutex, listener, port = instance
    try:
        from ui2 import Application, create_root

        root = create_root()
        application = Application(root, launch_uri=uri)
        threading.Thread(
            target=_serve_instance_requests,
            args=(listener, application),
            daemon=True,
        ).start()
        root.mainloop()
    finally:
        _release_instance(kernel32, mutex, listener, port)


if __name__ == "__main__":
    main()

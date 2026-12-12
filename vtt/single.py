"""Single-instance guard over a QLocalServer."""
from PySide6.QtNetwork import QLocalServer, QLocalSocket

TIMEOUT_MS = 500


def notify_running(name: str, message: bytes) -> bool:
    """Send message to a running instance. True if one answered (the caller should exit)."""
    sock = QLocalSocket()
    sock.connectToServer(name)
    if not sock.waitForConnected(TIMEOUT_MS):
        return False
    sock.write(message or b"")
    sock.flush()
    sock.waitForBytesWritten(TIMEOUT_MS)
    sock.disconnectFromServer()
    return True


def claim(name: str):
    """Become the single instance. Returns the listening server, or None if another runs."""
    probe = QLocalSocket()
    probe.connectToServer(name)
    if probe.waitForConnected(TIMEOUT_MS):
        probe.disconnectFromServer()
        return None
    QLocalServer.removeServer(name)  # stale socket from a crash
    server = QLocalServer()
    if not server.listen(name):
        return None
    return server

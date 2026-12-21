import logging
import os
import sys

def main():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "folio.settings")
    import django
    django.setup()
    from django.conf import settings
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor
    from PySide6.QtCore import QLockFile
    from PySide6.QtWidgets import QApplication, QMessageBox
    from folio.window import Window
    app = QApplication(sys.argv)
    from folio.desktop_style import apply_theme
    apply_theme(app)
    app.setApplicationName("Doc-Ver")
    from pathlib import Path
    from PySide6.QtGui import QIcon
    app.setWindowIcon(QIcon(str(Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent / "desktop")) / ("app.ico" if getattr(sys, "frozen", False) else "docver.ico"))))
    from folio.version import VERSION
    app.setApplicationVersion(VERSION)
    if "--smoke-test" in sys.argv:
        # Keep automated EXE checks separate from the user's desktop preferences.
        from PySide6.QtCore import QSettings
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope,
                          str(settings.DATA / "smoke-preferences"))
    lock = QLockFile(str(settings.DATA / "app.lock"))
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from hashlib import sha256
    endpoint = "folio-" + sha256(str(settings.DATA).encode()).hexdigest()[:24]
    def supported_uri(value):
        return any(value == scheme + "://open" or value.startswith(scheme + "://clone?")
                   for scheme in ("docver", "foliohistory"))

    uri = sys.argv[1] if len(sys.argv) == 2 and supported_uri(sys.argv[1]) else None
    if not lock.tryLock(0):
        if uri:
            socket = QLocalSocket()
            socket.connectToServer(endpoint)
            if socket.waitForConnected(2000):
                socket.write(uri.encode())
                socket.flush()
                socket.waitForBytesWritten(1500)
                socket.disconnectFromServer()
                return 0
        QMessageBox.information(None, "Doc-Ver", "Another instance is using this history store.")
        return 1
    logging.basicConfig(filename=settings.DATA / "folio.log", level=logging.INFO)
    try:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        window = Window()
        server = QLocalServer(app)
        server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        def received():
            socket = server.nextPendingConnection()
            def read_uri():
                text = bytes(socket.readAll()).decode(errors="replace")
                if len(text) < 4096 and supported_uri(text):
                    window.bring_to_front()
                    if "://clone?" in text:
                        window.open_uri(text)
            socket.readyRead.connect(read_uri)
            socket.disconnected.connect(socket.deleteLater)
            if socket.bytesAvailable():
                read_uri()
        server.newConnection.connect(received)
        server.listen(endpoint)
        window.show()
        if uri:
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0,lambda:window.open_uri(sys.argv[1]))
        if "--smoke-test" in sys.argv:
            from PySide6.QtCore import QTimer
            QTimer.singleShot(600, window.close)
        else:
            from PySide6.QtCore import QTimer
            from folio.onboarding import show
            QTimer.singleShot(0, lambda: show(window))
        return app.exec()
    except Exception as error:
        logging.exception("Startup failed")
        if "--smoke-test" not in sys.argv:
            QMessageBox.critical(None, "Startup failed", str(error))
        return 1

if __name__ == "__main__":
    sys.exit(main())

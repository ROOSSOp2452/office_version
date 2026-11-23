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
    app.setApplicationName("Folio History")
    lock = QLockFile(str(settings.DATA / "app.lock"))
    if not lock.tryLock(0):
        QMessageBox.information(None, "Folio History", "Another instance is using this history store.")
        return 1
    logging.basicConfig(filename=settings.DATA / "folio.log", level=logging.INFO)
    try:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        window = Window()
        window.show()
        if "--smoke-test" in sys.argv:
            from PySide6.QtCore import QTimer
            QTimer.singleShot(600, window.close)
        return app.exec()
    except Exception as error:
        logging.exception("Startup failed")
        if "--smoke-test" not in sys.argv:
            QMessageBox.critical(None, "Startup failed", str(error))
        return 1

if __name__ == "__main__":
    sys.exit(main())

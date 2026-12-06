"""First-run configuration; online sign-in is optional for local work."""
from pathlib import Path
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QLabel, QLineEdit, QMessageBox, QPushButton, QVBoxLayout)
from .configuration import default_server


def show(window, force=False):
    if not force and window.prefs.value("onboarding_complete", False, type=bool):
        return
    dialog = QDialog(window)
    dialog.setWindowTitle("Welcome to Doc-Ver")
    dialog.setMinimumWidth(480)
    layout = QVBoxLayout(dialog)
    introduction = QLabel("Edit anywhere. Track everything. Commit what matters.\n\n"
                         "Keep document history on this computer, even offline.\n"
                         "Connect to your team's server when you want to synchronize.")
    introduction.setWordWrap(True)
    layout.addWidget(introduction)
    form = QFormLayout()
    name = QLineEdit(window.prefs.value("author_name", ""))
    email = QLineEdit(window.prefs.value("author_email", ""))
    folder = QLineEdit(window.prefs.value("repository_location", str(Path.home() / "Documents" / "Doc-Ver")))
    address = QLineEdit(window.prefs.value("server", default_server()))
    address.setPlaceholderText("https://your-server.example (optional)")
    for label, control in (("Commit author", name), ("Author email", email),
                           ("Default repository folder", folder), ("Server", address)):
        form.addRow(label, control)
    browse = QPushButton("Choose folder…")
    def choose():
        value = QFileDialog.getExistingDirectory(dialog, "Default repository folder", folder.text())
        if value:
            folder.setText(value)
    browse.clicked.connect(choose)
    form.addRow("", browse)
    layout.addLayout(form)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
    def save():
        try:
            from django.core.validators import validate_email
            from django.core.exceptions import ValidationError
            from .session import origin
            if not name.text().strip():
                raise ValueError("Enter a commit author name.")
            validate_email(email.text().strip())
            server = origin(address.text()) if address.text().strip() else ""
            destination = Path(folder.text()).expanduser()
            if not destination.is_absolute():
                raise ValueError("Choose an absolute repository folder path.")
            destination.mkdir(parents=True, exist_ok=True)
        except (ValueError, OSError, ValidationError) as error:
            QMessageBox.warning(dialog, "Setup", str(error))
            return
        for key, value in (("author_name", name.text().strip()), ("author_email", email.text().strip()),
                           ("repository_location", str(destination)), ("server", server),
                           ("onboarding_complete", True)):
            window.prefs.setValue(key, value)
        window.prefs.sync()
        dialog.accept()
    buttons.accepted.connect(save)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    dialog.exec()

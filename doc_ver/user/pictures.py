from django.core.exceptions import ValidationError
from PySide6.QtCore import QByteArray, QBuffer, QIODevice, Qt
from PySide6.QtGui import QImageReader


def thumbnail(upload):
    if not upload or upload.size > 2 * 1024**2:
        raise ValidationError("Choose a PNG or JPEG under 2 MB.")
    stream = QBuffer()
    stream.setData(upload.read())
    stream.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(stream)
    if bytes(reader.format()) not in (b"png", b"jpeg") or not reader.size().isValid() or max(
            reader.size().width(), reader.size().height()) > 4096:
        raise ValidationError("Choose a PNG or JPEG up to 4096 pixels wide and high.")
    image = reader.read()
    if image.isNull():
        raise ValidationError("The image could not be opened.")
    output = QByteArray()
    buffer = QBuffer(output)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.scaled(256, 256, Qt.AspectRatioMode.KeepAspectRatio,
                 Qt.TransformationMode.SmoothTransformation).save(buffer, "PNG")
    return bytes(output)

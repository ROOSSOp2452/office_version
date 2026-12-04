from django.core.exceptions import ValidationError
from io import BytesIO
from PIL import Image, UnidentifiedImageError


def thumbnail(upload):
    if not upload or upload.size > 2 * 1024**2:
        raise ValidationError("Choose a PNG or JPEG under 2 MB.")
    try:
        with Image.open(BytesIO(upload.read())) as source:
            if source.format not in ("PNG", "JPEG") or max(source.size) > 4096:
                raise ValidationError("Choose a PNG or JPEG up to 4096 pixels wide and high.")
            image = source.convert("RGBA")
            image.thumbnail((256, 256), Image.Resampling.LANCZOS)
            output = BytesIO()
            image.save(output, "PNG")
            return output.getvalue()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as error:
        raise ValidationError("The image could not be opened.") from error

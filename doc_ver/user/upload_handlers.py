from django.conf import settings
from django.core.files.uploadhandler import FileUploadHandler, StopUpload


class SizeLimit(FileUploadHandler):
    """Stop streaming an oversized upload before the temporary file grows further."""
    def new_file(self, *args, **kwargs):
        super().new_file(*args, **kwargs)
        self.limit = 2 * 1024**2 if self.field_name == "picture" else settings.DOCUMENT_BYTES

    def receive_data_chunk(self, raw_data, start):
        if start + len(raw_data) > self.limit:
            self.request.upload_too_large = True
            raise StopUpload()
        return raw_data

    def file_complete(self, file_size):
        return None

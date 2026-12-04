from django.test.runner import DiscoverRunner


class WebRunner(DiscoverRunner):
    def build_suite(self, test_labels=None, **kwargs):
        # Desktop integration tests bootstrap a different Django project and database.
        return super().build_suite(test_labels or ["user", "folio", "website", "releases"], **kwargs)

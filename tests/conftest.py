import pytest
from django.conf import settings

OFF = settings.SETTINGS_MODULE == 'tests.settings_off'


def pytest_collection_modifyitems(config, items):
    # With the add-on off, every leak test must fail; one that passes means it proves nothing.
    for item in items:
        if OFF and item.get_closest_marker('leak'):
            item.add_marker(pytest.mark.xfail(strict=True, reason='Community leaks here'))

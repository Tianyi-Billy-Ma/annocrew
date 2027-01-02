"""Start-up guard and the defaults annocrew changes."""

import pytest
from django.core.exceptions import ImproperlyConfigured

from tests.conftest import OFF
from tests.fixtures import client_for, world  # noqa: F401


@pytest.mark.skipif(OFF, reason='checks the add-on itself')
def test_refuses_a_label_studio_without_what_isolation_needs(monkeypatch):
    """The guard checks the hooks themselves, defined on the class: an inherited method is not the one wrapped."""
    from tasks.api import AnnotationsListAPI

    from annocrew import patches

    patches.check()  # the supported release passes
    monkeypatch.delattr(AnnotationsListAPI, 'get_queryset')  # GenericAPIView's is still inherited
    assert callable(AnnotationsListAPI.get_queryset)
    with pytest.raises(ImproperlyConfigured, match='AnnotationsListAPI.get_queryset'):
        patches.check()


@pytest.mark.skipif(OFF, reason='checks the add-on itself')
def test_supports_exactly_1_23_2_unless_overridden(monkeypatch):
    import label_studio

    from annocrew import patches

    monkeypatch.delenv('ANNOCREW_ALLOW_UNTESTED_LABEL_STUDIO', raising=False)
    monkeypatch.setattr(label_studio, '__version__', '1.23.3')
    with pytest.raises(ImproperlyConfigured, match='1.23.2'):
        patches.check()
    monkeypatch.setenv('ANNOCREW_ALLOW_UNTESTED_LABEL_STUDIO', '1')
    patches.check()


def test_package_pins_the_supported_release():
    import tomllib
    from pathlib import Path

    project = tomllib.loads((Path(__file__).parents[1] / 'pyproject.toml').read_text())['project']
    assert project['dependencies'] == ['label-studio==1.23.2']


@pytest.mark.leak
def test_sign_up_needs_the_invite_link(world):
    from users.models import User

    form = {'email': 'stranger@example.com', 'password': 'pass12345pass', 'how_find_us': 'x'}
    anonymous = client_for(None, None)
    anonymous.get('/user/signup/')
    anonymous.defaults['HTTP_X_CSRFTOKEN'] = anonymous.cookies['csrftoken'].value  # the sign-up form checks CSRF
    assert anonymous.post('/user/signup/', form).status_code == 403
    assert not User.objects.filter(email='stranger@example.com').exists()
    token = world.project.organization.token
    assert anonymous.post(f'/user/signup/?token={token}', form).status_code == 302
    assert User.objects.filter(email='stranger@example.com').exists()


@pytest.mark.parametrize('argv, host', [
    ([], '127.0.0.1'),
    (['start', '--no-browser', '--port', '8080'], '127.0.0.1'),
    (['start', '--internal-host', '0.0.0.0'], '0.0.0.0'),
    (['start', '--internal-host=0.0.0.0'], '0.0.0.0'),
])  # fmt: skip
def test_server_listens_only_on_this_machine_by_default(argv, host):
    from label_studio.core.argparser import parse_input_args

    from annocrew.cli import server_args

    assert parse_input_args(server_args(argv)).internal_host == host


def test_python_range_is_the_tested_one():
    import tomllib
    from pathlib import Path

    project = tomllib.loads((Path(__file__).parents[1] / 'pyproject.toml').read_text())['project']
    assert project['requires-python'] == '>=3.10,<3.14'


def test_tables_match_the_0_1_0_migration(db):
    """0.1.0's migration still describes annocrew's tables, so a 0.1.0 database opens unchanged."""
    from django.core.management import call_command

    call_command('makemigrations', 'annocrew', '--check', '--dry-run', verbosity=0)

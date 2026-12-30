"""Start-up guard and the defaults annocrew changes."""

import pytest
from django.core.exceptions import ImproperlyConfigured

from tests.conftest import OFF
from tests.fixtures import client_for, world  # noqa: F401


@pytest.mark.skipif(OFF, reason='checks the add-on itself')
def test_refuses_a_label_studio_without_what_isolation_needs(monkeypatch):
    """The guard checks the hooks themselves: a build whose version looks new enough but lacks one is refused."""
    import label_studio
    from data_manager.api import TaskPagination

    from annocrew import patches

    patches.check()  # the supported release passes
    monkeypatch.setattr(label_studio, '__version__', '1.24.0.dev0')
    monkeypatch.delattr(TaskPagination, 'paginate_totals_queryset')
    with pytest.raises(ImproperlyConfigured, match='paginate_totals_queryset'):
        patches.check()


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

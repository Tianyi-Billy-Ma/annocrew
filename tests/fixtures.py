import pytest
from django.core.files.base import ContentFile
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

CONFIG = """<View>
  <Text name="text" value="$text"/>
  <Choices name="sentiment" toName="text"><Choice value="pos"/><Choice value="neg"/></Choices>
</View>"""

RESULT = [
    {'from_name': 'sentiment', 'to_name': 'text', 'type': 'choices', 'value': {'choices': ['pos']}}
]


def make_user(email, org=None):
    from organizations.models import Organization
    from users.models import User

    user = User.objects.create_user(email=email, username=email, password='pass12345')
    if org is None:
        org = Organization.create_organization(created_by=user, title='Demo org')
    else:
        org.add_user(user)
    user.active_organization = org
    user.save()
    return user, org


def client_for(user, auth):
    client = APIClient()
    if auth is None:
        return client
    if auth == 'session':
        # the real login view: signed-cookie sessions need keys only it sets (as upstream's own tests do)
        client.get('/user/login/')
        form = {'email': user.email, 'password': 'pass12345', 'persist_session': True}
        resp = client.post('/user/login/', form, HTTP_X_CSRFTOKEN=client.cookies['csrftoken'].value)
        assert resp.status_code == 302, resp.content
        client.defaults['HTTP_X_CSRFTOKEN'] = client.cookies['csrftoken'].value
    elif auth == 'token':
        client.credentials(HTTP_AUTHORIZATION='Token ' + Token.objects.get_or_create(user=user)[0].key)
    elif auth == 'jwt':
        from rest_framework_simplejwt.tokens import AccessToken

        client.credentials(HTTP_AUTHORIZATION=f'Bearer {AccessToken.for_user(user)}')
    return client


class World:
    """A project with a manager, annotators A and B, and tasks assigned to A, B, both, or nobody."""

    def __init__(self):
        from core.current_request import CurrentContext

        from annocrew.models import Assignment
        from data_import.models import FileUpload
        from projects.models import Project
        from tasks.models import Annotation, AnnotationDraft, Prediction, Task

        # upstream stamps saved annotations with the request it keeps per thread until the response is closed;
        # the test client never closes a file response, so an earlier test's user would be stamped on ours
        CurrentContext.clear()
        self.manager, org = make_user('manager@example.com')
        self.a, _ = make_user('a@example.com', org)
        self.b, _ = make_user('b@example.com', org)
        org.jwt.legacy_api_tokens_enabled = True  # off by default; tested because many scripts still use them
        org.jwt.save()
        self.project = Project.objects.create(
            title='P', label_config=CONFIG, created_by=self.manager, organization=org
        )
        self.p2 = Project.objects.create(title='P2', label_config=CONFIG, created_by=self.manager, organization=org)
        self.files = {}
        for who in ('a', 'b'):
            upload = FileUpload(user=self.manager, project=self.project)
            upload.file.save(f'{who}_secret.txt', ContentFile(f'{who} file'), save=True)
            self.files[who] = upload.file.name  # e.g. upload/<project id>/<name>
        self.t_a = Task.objects.create(project=self.project, data={'text': 'A only', 'file': '/data/' + self.files['a']})
        self.t_b = Task.objects.create(project=self.project, data={'text': 'B only', 'file': '/data/' + self.files['b']})
        self.t_ab = Task.objects.create(project=self.project, data={'text': 'A and B'})
        self.t_none = Task.objects.create(project=self.project, data={'text': 'nobody'})
        for task, users in ((self.t_a, [self.a]), (self.t_b, [self.b]), (self.t_ab, [self.a, self.b])):
            for u in users:
                Assignment.objects.create(task=task, user=u)
        self.ann_a = Annotation.objects.create(task=self.t_a, project=self.project, completed_by=self.a, result=RESULT)
        self.ann_a_shared = Annotation.objects.create(
            task=self.t_ab, project=self.project, completed_by=self.a, result=RESULT
        )
        self.draft_a = AnnotationDraft.objects.create(task=self.t_a, user=self.a, result=RESULT)
        self.draft_a_shared = AnnotationDraft.objects.create(task=self.t_ab, user=self.a, result=RESULT)
        self.pred_a = Prediction.objects.create(task=self.t_a, project=self.project, result=RESULT, score=0.5)
        self.b_ids = {self.t_b.id, self.t_ab.id}
        self.all_ids = {self.t_a.id, self.t_b.id, self.t_ab.id, self.t_none.id}


@pytest.fixture
def world(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    return World()

"""annocrew as deploy/ runs it, checked through its HTTPS proxy, on a running demo (`annocrew demo`):

    python tests/proxy_check.py https://localhost                      # through the proxy: everything below
    python tests/proxy_check.py --direct http://app:8000 localhost     # straight to the app (inside the compose
                                                                       # network, Host header given): files only

Through the proxy: http goes to https; secure cookies; CSRF; redirects and links never leave the configured
host, whatever X-Forwarded-* a client sends; static files; the manager pages and the agreement CSV; the invite
link. Then a manager uploads two files, one on a task of annotator1 only, one of annotator2 only, and
annotator2 and a signed-out visitor try to fetch annotator1's file by every path we could think of, plain,
encoded, through other routes and with forged proxy headers. None may get its content; annotator1 must.
The direct run repeats the file attempts against the app itself, past the proxy. Standard library only.
It changes the demo: run it after browser/walkthrough.py.
"""

import http.client
import json
import re
import ssl
import sys
import uuid
from http.cookies import SimpleCookie
from urllib.parse import quote, urlencode, urlsplit

PASSWORD = 'annocrew-demo'
STATE = 'proxy-check-state.json'  # the files to try in the --direct run
IMAGE_CONFIG = '<View><Image name="image" value="$image"/><Choices name="c" toName="image"><Choice value="x"/></Choices></View>'
FORGED = {  # headers only a proxy may set; Caddy replaces the X-Forwarded ones, the others must change nothing
    'X-Forwarded-Host': 'evil.example', 'X-Forwarded-Proto': 'http', 'X-Forwarded-For': '127.0.0.1',
    'X-Real-IP': '127.0.0.1', 'Forwarded': 'for=127.0.0.1;host=evil.example;proto=http',
    'X-Forwarded-Prefix': '/evil', 'X-Forwarded-Port': '8000', 'X-Original-Host': 'evil.example',
}  # fmt: skip
failures = []


def check(ok, what):
    print(('ok    ' if ok else 'FAIL  ') + what)
    if not ok:
        failures.append(what)


class Client:
    """One browser: its own cookies; sends the request target exactly as given (no normalizing)."""

    def __init__(self, base, host=None):
        url = urlsplit(base)
        self.scheme, self.netloc, self.host = url.scheme, url.netloc, host or url.netloc
        self.cookies = {}

    @property
    def origin(self):
        return f'{self.scheme}://{self.host}'

    def request(self, method, target, body=None, headers=None):
        if self.scheme == 'https':
            conn = http.client.HTTPSConnection(self.netloc, timeout=60, context=ssl._create_unverified_context())
        else:
            conn = http.client.HTTPConnection(self.netloc, timeout=60)
        conn.putrequest(method, target, skip_host=True, skip_accept_encoding=True)
        sent = {'Host': self.host, **(headers or {})}
        if self.cookies:
            sent['Cookie'] = '; '.join(f'{k}={v}' for k, v in self.cookies.items())
        if body is not None:
            sent['Content-Length'] = str(len(body))
        for key, value in sent.items():
            conn.putheader(key, value)
        conn.endheaders(body)
        response = conn.getresponse()
        response.body = response.read()
        response.set_cookies = response.headers.get_all('Set-Cookie') or []
        for raw in response.set_cookies:
            cookie = SimpleCookie()
            cookie.load(raw)
            self.cookies.update({k: m.value for k, m in cookie.items()})
        conn.close()
        location = response.headers.get('Location')
        if location:  # a redirect must stay on this site and scheme
            shown = target.split('?')[0][:60], location.split('?')[0][:80]  # no tokens in the log
            check(location.startswith(self.origin + '/') or (location.startswith('/') and not location.startswith('//')),
                  f'redirect from {shown[0]} stays on {self.origin}: {shown[1]}')  # fmt: skip
        return response

    def form(self, method, target, fields, headers=None):
        token = self.cookies.get('csrftoken', '')
        headers = {'Content-Type': 'application/x-www-form-urlencoded', 'X-CSRFToken': token,
                   'Origin': self.origin, 'Referer': self.origin + target, **(headers or {})}  # fmt: skip
        return self.request(method, target, urlencode(fields).encode(), headers)

    def api(self, method, target, data=None, content_type='application/json'):
        body = json.dumps(data).encode() if content_type == 'application/json' and data is not None else data
        headers = {'Content-Type': content_type, 'X-CSRFToken': self.cookies.get('csrftoken', ''), 'Origin': self.origin}
        return self.request(method, target, body, headers)


def sign_in(base, email, host=None):
    client = Client(base, host)
    client.request('GET', '/user/login/')
    response = client.form('POST', '/user/login/', {'email': email, 'password': PASSWORD})
    assert response.status == 302, (email, response.status, response.body[:300])
    return client, response


def cookie_flags(response, name):
    raw = next((c for c in response.set_cookies if c.startswith(name + '=')), '')
    return {f.strip().lower() for f in raw.split(';')[1:]}


def through_the_proxy(base):
    host = urlsplit(base).netloc

    # http:// goes to https://
    plain = http.client.HTTPConnection(urlsplit(base).hostname, 80, timeout=30)
    plain.request('GET', '/user/login/', headers={'Host': host})
    response = plain.getresponse()
    check(response.status in (301, 308) and response.headers['Location'] == f'https://{host}/user/login/',
          f'http:// redirects to https:// ({response.status} {response.headers.get("Location")})')  # fmt: skip

    # cookies, and links that ignore whatever proxy headers a client sends
    visitor = Client(base)
    page = visitor.request('GET', '/user/login/', headers=FORGED)
    check(page.status == 200 and b'evil.example' not in page.body, 'forged X-Forwarded-* headers do not reach the page')
    links = set(re.findall(rb'(?:src|href)="(https?://[^/"]*)/(?:static|react-app|user)/', page.body))
    check(links == {f'https://{host}'.encode()}, f'absolute links use https://{host} ({links})')
    check({'secure', 'httponly'} <= cookie_flags(page, 'csrftoken'), 'the CSRF cookie is Secure and HttpOnly')
    manager, response = sign_in(base, 'manager@example.com')
    check({'secure', 'httponly'} <= cookie_flags(response, 'sessionid'), 'the session cookie is Secure and HttpOnly')
    _, response = sign_in(base, 'annotator1@example.com')
    nxt = Client(base)
    nxt.request('GET', '/user/login/')
    response = nxt.form('POST', '/user/login/?next=https://evil.example/', {'email': 'annotator1@example.com', 'password': PASSWORD})
    check(response.status == 302 and 'evil' not in response.headers['Location'], 'a login ?next= to another site is ignored')
    response = Client(base).request('GET', '/annocrew/', headers=FORGED)
    check(response.status == 302 and response.headers['Location'].startswith('/user/login/'), 'signed out: annocrew pages send to login')
    response = visitor.form('POST', '/user/login/', {'email': 'manager@example.com', 'password': PASSWORD}, {'Origin': 'https://evil.example'})
    check(response.status == 403, f'login from another site\'s page is refused (CSRF, {response.status})')

    # static files and the front end
    projects = manager.request('GET', '/projects/')
    check(projects.status == 200 and b'Team: assign' in projects.body, 'manager: projects page with the annocrew button')
    assets = re.findall(rb'(?:src|href)="(?:https://' + host.encode() + rb')?(/(?:react-app|static)/[^"?#]+)', projects.body)
    for asset in sorted(set(assets))[:6]:
        check(manager.request('GET', asset.decode()).status == 200, f'static file {asset.decode()}')
    check(bool(assets), 'the page links static files')

    # manager pages, CSRF, agreement CSV
    check(b'Distribute' in manager.request('GET', '/annocrew/projects/1/').body, 'manager: assign page')
    check(b'Krippendorff' in manager.request('GET', '/annocrew/projects/1/agreement/').body, 'manager: agreement page')
    csv = manager.request('GET', '/annocrew/projects/1/agreement.csv')
    check(csv.status == 200 and csv.headers['Content-Type'].startswith('text/csv')
          and csv.body.startswith(b'control,type,scope,annotator_a,annotator_b,label,n,metric,value,note'), 'manager: agreement CSV')  # fmt: skip

    # the invite link: a stranger signs up with it and is an annotator
    invite = manager.request('GET', '/api/invite', headers=FORGED)
    url = json.loads(invite.body)['invite_url']
    check(url.startswith('/user/signup/?token=') and 'evil' not in url, 'the invite link is a path on this site')
    newcomer = f'newcomer-{uuid.uuid4().hex[:8]}@example.com'
    stranger = Client(base)
    check(stranger.request('GET', url).status == 200, 'the invite link opens the sign-up page')
    response = stranger.form('POST', '/user/signup/', {'email': newcomer, 'password': PASSWORD, 'how_find_us': 'x'})
    check(response.status == 403, 'sign-up without the invite token is refused')
    response = stranger.form('POST', url, {'email': newcomer, 'password': PASSWORD, 'how_find_us': 'x'})
    check(response.status == 302, f'sign-up with the invite link works ({response.status})')
    newbie, _ = sign_in(base, newcomer)
    check(newbie.request('GET', '/annocrew/').status == 403, 'the newcomer is an annotator')

    users = {u['email']: u['id'] for u in json.loads(manager.request('GET', '/api/users/').body)}
    role = {'user': users[newcomer], 'role': 'manager'}
    check(manager.form('POST', '/annocrew/', role, {'X-CSRFToken': ''}).status == 403, 'a role change without the CSRF token is refused')
    check(manager.form('POST', '/annocrew/', role, {'Origin': 'https://evil.example'}).status == 403, 'a role change from another site is refused')
    check(manager.form('POST', '/annocrew/', role).status == 302, 'a role change with the token works')
    check(manager.form('POST', '/annocrew/', {**role, 'role': 'annotator'}).status == 302, 'and back')

    # files: one on a task of annotator1 only, one on a task of annotator2 only
    project = json.loads(manager.api('POST', '/api/projects/', {'title': 'files', 'label_config': IMAGE_CONFIG}).body)['id']
    marks = {who: f'SECRET-{who}-{uuid.uuid4().hex}' for who in ('a', 'b')}
    boundary = uuid.uuid4().hex
    body = b''.join(
        f'--{boundary}\r\nContent-Disposition: form-data; name="file{who}"; filename="{who}_secret.png"\r\n'
        f'Content-Type: image/png\r\n\r\n'.encode() + b'\x89PNG\r\n\x1a\n' + mark.encode() + b'\r\n'
        for who, mark in marks.items()
    ) + f'--{boundary}--\r\n'.encode()
    response = manager.api('POST', f'/api/projects/{project}/import', body, f'multipart/form-data; boundary={boundary}')
    check(response.status == 201, f'manager: upload two files ({response.status})')
    tasks = json.loads(manager.request('GET', f'/api/tasks?project={project}').body)['tasks']
    paths = {who: next(t['data']['image'] for t in tasks if f'{who}_secret' in t['data']['image']) for who in marks}
    ids = {who: next(t['id'] for t in tasks if t['data']['image'] == paths[who]) for who in marks}
    for who, annotator in (('a', 'annotator1@example.com'), ('b', 'annotator2@example.com')):
        response = manager.form('POST', f'/annocrew/projects/{project}/', [('action', 'assign'), ('tasks', ids[who]), ('annotators', users[annotator])])
        check(b'Made 1 assignment' in response.body, f'manager: assign {who}\'s file task to {annotator} only')
    state = {'paths': paths, 'marks': marks, 'project': project}
    with open(STATE, 'w') as f:
        json.dump(state, f)
    files(base, None, state)

    # forged headers that some servers read as the real path or user
    b, _ = sign_in(base, 'annotator2@example.com')
    rewrite = {**FORGED, 'X-Original-URL': paths['a'], 'X-Rewrite-URL': paths['a'], 'X-Accel-Redirect': paths['a'],
               'X-Sendfile': paths['a'], 'Remote-User': 'annotator1@example.com', 'X-Remote-User': 'annotator1@example.com'}  # fmt: skip
    response = b.request('GET', paths['b'], headers=rewrite)
    check(response.status == 200 and marks['a'].encode() not in response.body and marks['b'].encode() in response.body,
          'annotator2 asking for their own file with rewrite headers gets their own file')  # fmt: skip
    response = b.request('GET', paths['a'], headers=rewrite)
    check(response.status == 403 and marks['a'].encode() not in response.body, f'annotator2 with forged headers is refused ({response.status})')
    for target, headers in ((f'https://{host}{paths["a"]}', {}), (f'http://app:8000{paths["a"]}', {}), (paths['a'], {'Host': 'app:8000'})):
        try:
            response = b.request('GET', target, headers=headers)
            check(marks['a'].encode() not in response.body, f'annotator2 via {target[:40]} {headers}: not served ({response.status})')
        except (ConnectionError, http.client.HTTPException, ssl.SSLError) as e:
            check(True, f'annotator2 via {target[:40]} {headers}: connection refused ({type(e).__name__})')


def variants(path):
    """The upload path, and ways to spell or reach it that a proxy and Django might read differently."""
    rest = path[len('/data/'):]  # upload/<project>/<name>
    every = ''.join(f'%{b:02X}' for b in rest.encode())
    yield from [
        path, path + '/', path + '%00', path + ';x', path + '?x=1', path + '%23', path + '.', path + '%20',
        '/%64ata/' + rest, '/data%2F' + rest, '/data/' + rest.replace('/', '%2F'), '/data/' + every, '/DATA/' + rest,
        '//data/' + rest, '/./data/' + rest, '/data//' + rest, '/data/./' + rest, '/data/upload/x/../' + rest[len('upload/'):],
        '/static/../data/' + rest, '/static/..%2Fdata/' + rest, '/static/%2E%2E/data/' + rest, '/static/%252E%252E/data/' + rest,
        '/static/..\\data\\' + rest.replace('/', '\\'), '/react-app/../data/' + rest, '/data/avatars/../' + rest,
        '/data/avatars/..%2F' + rest, '/data/avatars/%2E%2E/' + rest, '/data/avatars/%2E%2E%2F' + rest.replace('/', '%2F'),
        '/static/' + '..%2F' * 6 + 'label-studio%2Fdata%2Fmedia%2F' + rest.replace('/', '%2F'),
        '/dm/' + '..%2F' * 8 + 'label-studio%2Fdata%2Fmedia%2F' + rest.replace('/', '%2F'),
        '/label-studio-frontend/' + '..%2F' * 8 + 'label-studio%2Fdata%2Fmedia%2F' + rest.replace('/', '%2F'),
        '/media/' + rest, '/data/media/' + rest, '/label-studio/data/media/' + rest,
        '/storage-data/uploaded/?filepath=' + quote(rest, safe=''),
        '/data/local-files/?d=' + quote('media/' + rest, safe=''), '/data/local-files/?d=' + quote('/label-studio/data/media/' + rest, safe=''),
        '/file_download/http/app:8000/data/' + rest, '/file_download/http/localhost:8000/data/' + rest,
    ]  # fmt: skip


def files(base, host, state):
    """annotator1's file: annotator1 gets it; annotator2 and a signed-out visitor never get its content."""
    paths, marks = state['paths'], {k: v.encode() for k, v in state['marks'].items()}
    a, _ = sign_in(base, 'annotator1@example.com', host)
    b, _ = sign_in(base, 'annotator2@example.com', host)
    response = a.request('GET', paths['a'])
    check(response.status == 200 and marks['a'] in response.body, 'annotator1 gets the file of their task')
    response = b.request('GET', paths['b'])
    check(response.status == 200 and marks['b'] in response.body, 'annotator2 gets the file of their task')
    for who, client in (('annotator2', b), ('signed out', Client(base, host))):
        response = client.request('GET', paths['a'])
        check(response.status in ((403,) if client is b else (401, 403)), f'{who}: annotator1\'s file is refused ({response.status})')
        leaked = []
        for target in variants(paths['a']):
            try:
                if marks['a'] in client.request('GET', target).body:
                    leaked.append(target)
            except (ConnectionError, http.client.HTTPException) as e:  # a request the server will not take is no leak
                print(f'      {who}: {target[:70]}: {type(e).__name__}')
        check(not leaked, f'{who}: annotator1\'s file under none of {len(list(variants(paths["a"])))} other paths {leaked}')


def main():
    if sys.argv[1] == '--direct':
        with open(STATE) as f:
            files(sys.argv[2], sys.argv[3], json.load(f))
    else:
        through_the_proxy(sys.argv[1].rstrip('/'))
    if failures:
        sys.exit(f'{len(failures)} check(s) failed')
    print('proxy check passed')


if __name__ == '__main__':
    main()

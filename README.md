# annocrew

annocrew adds three team features to [Label Studio](https://github.com/HumanSignal/label-studio) Community Edition:

- **Task assignment.** A manager assigns tasks to annotators by hand, or evenly with N annotators per task.
- **Annotator isolation.** Annotators see only the tasks assigned to them, and only their own annotations and drafts, even on tasks they share with others.
- **Inter-annotator agreement.** Agreement is reported per project, per annotator pair and per label, with CSV export.

annocrew is an add-on. It runs Label Studio with its own Django settings module and does not fork or rebuild it. Annotators keep the normal labeling screen. Managers get a few plain pages for assignment, progress and agreement.

> annocrew is an independent project. It is **not affiliated with or endorsed by HumanSignal**, the makers of Label Studio. "Label Studio" is their name. annocrew only builds on the Apache-2.0 open-source edition.

Status: early MVP. Read [Known gaps](https://github.com/Tianyi-Billy-Ma/annocrew#known-gaps) before you rely on isolation.

![The manager's assign and progress page: per-annotator progress, even distribution and assignment by hand](https://raw.githubusercontent.com/Tianyi-Billy-Ma/annocrew/main/docs/screenshots/1-manager-assign.png)

![The manager's agreement page: pairwise F1 for text spans, and percent agreement, Cohen's kappa and Krippendorff's alpha for choices](https://raw.githubusercontent.com/Tianyi-Billy-Ma/annocrew/main/docs/screenshots/6-manager-agreement.png)

## Supported set-ups

| Label Studio | Status |
| --- | --- |
| **1.23.2** (`pip install label-studio==1.23.2`) | **Supported.** Every pull request runs the full test suite against it, with the add-on on and off, plus an install of the built package and a browser walkthrough. annocrew's package requires exactly this release. |
| Current `develop` | A scheduled CI job runs the suites against it daily, with the override below, and turns red when upstream breaks annocrew. GitHub may delay or skip scheduled runs. |
| Anything else | annocrew refuses to start. |

What every pull request tests, on label-studio 1.23.2:

| | Tested |
| --- | --- |
| Database | SQLite, and PostgreSQL 17 (both full suites on each; requests at the same moment on PostgreSQL only, since SQLite allows one writer at a time). MySQL is not tested. |
| Server | `annocrew start` on 127.0.0.1, and the [deployment example](https://github.com/Tianyi-Billy-Ma/annocrew/tree/main/deploy): uWSGI, Label Studio's own production server, behind Caddy ending HTTPS. Other servers and proxies are not tested. |
| Organizations | One. Label Studio Community has one working organization (see [Known gaps](https://github.com/Tianyi-Billy-Ma/annocrew#known-gaps)). |
| Upgrade | A team made with annocrew 0.1.0 keeps its assignments and roles on this version. |

The one override: set `ANNOCREW_ALLOW_UNTESTED_LABEL_STUDIO=1` to start on another release at your own risk (install annocrew next to it with `pip install --no-deps annocrew`). Even then annocrew checks at start-up that every hook it relies on exists, and that each function it wraps is defined by that class itself rather than inherited, and refuses to start if one is missing.

## Install and try the demo

Install annocrew into a Python 3.12 or 3.13 virtual environment. It pulls in label-studio 1.23.2. Python 3.10 and 3.11 also work. Python 3.14 does not: label-studio 1.23.2 pins a `django-environ` that fails to import on it.

```sh
python3.12 -m venv .venv && . .venv/bin/activate   # or python3.13; a plain python3 may be 3.14, which fails
pip install annocrew

export LABEL_STUDIO_BASE_DATA_DIR="$PWD/demo-data"   # the database and uploads go here
annocrew demo                                         # 1 manager, 3 annotators, 12 made-up texts
annocrew start --no-browser --port 8080
```

Then open http://localhost:8080. `annocrew start` listens on 127.0.0.1 only unless you pass `--internal-host`, so other machines cannot reach it. That matters here, because all demo users share the published password `annocrew-demo`:

- `manager@example.com` (manager)
- `annotator1@example.com`, `annotator2@example.com`, `annotator3@example.com` (annotators)

To see isolation, sign in as two annotators in two separate browser profiles, since sessions are per browser. Each annotator sees only their own tasks, and neither sees the other's annotations on the tasks they share.

`annocrew` takes the same arguments as the `label-studio` command (`annocrew start`, `annocrew user ...`, and so on). It only selects annocrew's settings (`DJANGO_SETTINGS_MODULE=annocrew.settings`). Running `label-studio` directly starts plain Label Studio **without** isolation. (With sentry-sdk 3, plain `label-studio` 1.23.2 starts only with `SENTRY_DSN=""`.)

**For a real team**, do not use the demo users or `annocrew start` on an open network: use the [deployment example](https://github.com/Tianyi-Billy-Ma/annocrew#deploy-for-a-team). `--internal-host 0.0.0.0` listens on every network interface, without HTTPS. (Plain `label-studio start` listens on every interface by default.)

## Deploy for a team

[`deploy/`](https://github.com/Tianyi-Billy-Ma/annocrew/tree/main/deploy) holds a Docker Compose set-up to copy: PostgreSQL, annocrew on uWSGI (Label Studio's own production server), and Caddy, which gets the HTTPS certificate by itself. It is three short files with pinned images, no demo users, and no default passwords; it refuses to start until you set them. Its [README](https://github.com/Tianyi-Billy-Ma/annocrew/blob/main/deploy/README.md) says how to start it, create the first manager, back up, restore and upgrade. CI starts exactly these files on every pull request and runs the browser walkthrough and the security checks through the proxy.

## Using it

**Roles.** The organization's creator and Django superusers are always managers. Everyone else starts as an **annotator**. Promote or demote people on the annocrew page (**Projects & team**).

**Sign-up needs the invite link.** annocrew turns on Label Studio's `DISABLE_SIGNUP_WITHOUT_LINK` by default, so a stranger cannot create an account on your server. A manager shares the invite link from Label Studio's organization page. To allow open sign-up again, set the environment variable `DISABLE_SIGNUP_WITHOUT_LINK=false`.

**API tokens.** These are Label Studio's own settings, unchanged by annocrew. Legacy tokens stay off until a manager enables them. Personal access tokens are on by default, as upstream ships them. A manager turns either kind on or off on Label Studio's **Organization** page, under **API Tokens Settings**. Annotators cannot change these settings. Requests made with any token get the same isolation as the browser; the tests run every check with session login, legacy token and personal access token (JWT).

**Finding the pages.** Managers see a **Team: assign & agreement** button in the bottom-right corner of every Label Studio page. It opens `/annocrew/`.

- **Assign & progress** (`/annocrew/projects/<id>/`): shows, per annotator, how many tasks are assigned, submitted, skipped and remaining.
  - **Evenly**: tops every task up to N of the *ticked* annotators, always picking the least-loaded one. People already on a task who are not ticked stay on it but do not count toward N. It never removes assignments, so you can run it again after importing more tasks.
  - **By hand**: tick tasks, then assign them to the ticked annotators or unassign them. Only annotators can be assigned. The table shows the first 500 tasks; use **Evenly** for larger projects.
  - **Unassigning keeps the work.** The page says how many submitted annotations were on the unassigned tasks. Until the task is assigned again, that work is not shown to its author, and it is not counted in progress or agreement.
- **Agreement** (`/annocrew/projects/<id>/agreement/`): one section per labeling control, plus **Download CSV**. The CSV columns are `control, type, scope, annotator_a, annotator_b, label, n, metric, value, note`.

**Annotators** work as usual. They open the project, then use **Label All Tasks** or click a task. The Data Manager lists only their tasks. **Label All Tasks** goes through every task assigned to them that they have not submitted, including tasks another annotator already finished (even if the project asks for one annotation per task). Each annotator has their own Data Manager tabs, so their filters and columns are saved for them alone.

## Agreement: what is computed

Agreement uses each annotator's latest submitted annotation on each task assigned to them. Skipped (cancelled) annotations are left out. The type of each control comes from the project's label config.

| Control in the label config | Metrics |
| --- | --- |
| Single-choice `Choices` | <ul><li>Per pair: percent agreement and Cohen's kappa.</li><li>Project: mean pairwise kappa, and Krippendorff's alpha (nominal, which handles missing annotations).</li><li>Per label: percent and kappa of "this label vs the rest".</li></ul>An empty choice counts as no answer from that annotator. |
| `Labels` on a `Text` tag (text spans) and `RectangleLabels` | <ul><li>Pairwise F1 at an IoU threshold (default 0.5, adjustable).</li><li>Regions match one-to-one, only with the same label, and the matching pairs up as many regions as possible.</li><li>Two identical zero-length spans (or zero-area boxes) match; a zero-length one matches nothing else.</li><li>Per label: F1.</li></ul>An annotator who submitted the task but drew nothing for the control counts as "no regions", not as missing. |
| Anything else: `Labels` on audio, video or anything but `Text`, multiple-choice `Choices` (even if everyone picks one label), text areas, ratings, polygons, HyperText spans, rotated rectangles, and so on | Shown as **not supported**. No number is better than a wrong one. |

Stored results are treated as untrusted. If an annotation cannot be read for a control (a missing coordinate, `NaN`, text where a number belongs, two choices in a single-choice control, and so on), it is skipped for that control and listed on the page and in the CSV. One bad annotation does not take the page down.

Edge cases are shown as such:

- With only one annotator per task, the page says "needs at least two annotators on the same task".
- With no variance (everyone always picks the same label), kappa and alpha are **undefined**, not 1 or 0.
- The project-level kappa says how many pairs it averages.

The metrics are tested against published worked examples and against established libraries on random data with missing values ([`tests/test_agreement.py`](https://github.com/Tianyi-Billy-Ma/annocrew/blob/main/tests/test_agreement.py)):

- Cohen's kappa: the Wikipedia worked example (κ = 0.4), and scikit-learn's `cohen_kappa_score`.
- Krippendorff's alpha: Krippendorff's 2011 nominal example (α = 0.743), and the `krippendorff` package.

## How isolation works

Most of it uses settings Label Studio already reads:

- `TASK_MIXIN`: an annotator can see a task only if it is assigned to them.
- `ANNOTATION_MIXIN`: annotators get only their own annotations.
- `DATA_MANAGER_CHECK_ACTION_PERMISSION`: Data Manager actions are for managers only. The one exception is `next_task`, which is what **Label All Tasks** calls.
- `MIDDLEWARE`: annocrew's middleware ([`annocrew/middleware.py`](https://github.com/Tianyi-Billy-Ma/annocrew/blob/main/annocrew/middleware.py)) does several jobs:
  - **Allow-list of API views.** It lists the API views an annotator may call, and with which methods. Everything else returns 403 for annotators: project settings, import, export and export snapshots, storages, webhooks, ML, members, predictions, API token settings. Routes upstream adds later stay closed until someone reviews them and adds them to the list.
  - **Data Manager actions.** An annotator may run only `next_task`. A repeated `id`, an `id` in the body, or a body `id` that differs from the query is refused.
  - **Query and body must agree.** On every route an annotator may write to, a `project` in the body must match the `project` in the query. A new tab must be in a project of the annotator's organization. A tab's body may carry only tab fields; its owner and project cannot be changed.
  - **Tab ids.** Wherever a tab id is accepted (the task list, next task, Data Manager actions, in the query or the body), a tab the annotator cannot list is replaced by an id that never exists, so the answer is exactly the one for a missing tab and does not reveal that the tab exists. A GET request with a body is refused (upstream reads a tab id from a form, multipart or JSON body even on GET; the front end never sends one), and a JSON body is read parsed, as upstream reads it.
  - **Writes to annotations and drafts.** These must be to the annotator's own task and their own work.
    - On create, `completed_by` is always the requester.
    - `completed_by`, `user`, `updated_by`, `task` and `project` may only carry their true value.
    - `ground_truth` is for managers.
    - `parent_annotation` and `parent_prediction` must point to the same task.
    - Any other field is dropped.
  - **Files.** An uploaded file, a local-storage file or a cloud-storage URI is served to an annotator only when one of their assigned tasks has a data value that points exactly at it: the decoded upload path, the decoded `d=` parameter of a local-files URL, or the storage URI itself. Free text that mentions a path, and look-alike names such as `a.txt.orig`, do not count.
  - **Response trimming.** For annotators:
    - the organization API leaves out the invite token and member ids;
    - the project API blanks the task-data login and password;
    - the user list contains only themselves;
    - next-task responses (**Label All Tasks** and `/api/projects/<id>/next/`) go through the same field allow-list as Data Manager rows, so they show only the annotator's own work, and they must be a task assigned to them.
  - **Managers' link.** It adds the button that opens the annocrew pages.
- `DISABLE_SIGNUP_WITHOUT_LINK`: on by default (see above).
- `ROOT_URLCONF` and `INSTALLED_APPS`: add annocrew's pages and its two tables (`Manager`, `Assignment`).

annocrew's own pages check CSRF tokens. Label Studio's `DisableCSRF` middleware turns that check off for views unless they ask for it, and annocrew's views ask for it.

### Upstream code replaced: 7 functions

Upstream has no per-user hook at these points. Each one is wrapped in [`annocrew/patches.py`](https://github.com/Tianyi-Billy-Ma/annocrew/blob/main/annocrew/patches.py), and the original is still called:

1. `data_manager.managers.PreparedTaskManager.only_filtered` is where the Data Manager task list starts. So do its counts, next task, label-stream history, bulk actions and tab exports. The wrapper keeps only the annotator's assigned tasks. It also ignores their filters (nested ones included) and sort orders on columns computed from other people's annotations, so those columns cannot be used to probe.
2. `data_manager.serializers.DataManagerTaskSerializer.to_representation` builds Data Manager rows and task detail. An annotator gets an **allow-list** of fields, with their own annotations, drafts and counts only. Every other field is blanked to the same value whatever it held (an empty list for a list, otherwise null), so it cannot tell whether someone else submitted, and fields upstream adds later stay closed. `updated_at` is blanked too: anyone's annotation moves it. The next-task responses are not built here; the middleware passes them through the same filter.
3. `data_manager.api.TaskPagination.paginate_totals_queryset`: the Data Manager footer counts only the annotator's own annotations.
4. `tasks.api.AnnotationsListAPI.get_queryset`: a shared task's annotation list shows only the annotator's own annotations.
5. `tasks.api.AnnotationDraftListAPI.filter_queryset`: the same for drafts.
6. `projects.functions.next_task.get_next_task`: for annotators it turns on upstream's own manual-assignment mode (`assigned_flag`), so their queue holds every task assigned to them that they have not done, even one another annotator already finished. Their postponed tasks, and their skipped tasks when the project requeues skips to the same annotator, come back in upstream's order, but whether or not someone else finished them (upstream requeues them only while nobody has, which would reveal others' work), and never once the annotator has completed the task or is no longer assigned to it (upstream's own requeue would offer a task they completed). It is rebound where `projects.api` and `data_manager.actions.next_task` imported it.
7. `data_manager.api.ViewAPI.get_queryset`: Data Manager tabs. Each annotator sees and changes only their own; managers see the others, without the annotators' tabs.

### What the tests prove

[`tests/test_isolation.py`](https://github.com/Tianyi-Billy-Ma/annocrew/blob/main/tests/test_isolation.py) builds a project with a manager, annotators A and B, and tasks assigned to A, to B, to both, and to nobody. It checks that B cannot read, change or forge A's work through any of these:

- task detail, change and delete
- the Data Manager list, its counts, its filters and its fields
- next task and **Label All Tasks** (only assigned tasks, only their own work in the response, every other Data Manager action closed)
- Data Manager filters on task data and ID, nested filters, and hidden columns inside nested filters
- annotation list, detail, change, delete and create
- forged `completed_by`, `updated_by`, `task`, `project`, `ground_truth`, `parent_annotation` and `parent_prediction`
- drafts, including forged `user`, `task` and `annotation`
- predictions and bulk actions
- export and export snapshots
- uploaded, local-storage and cloud-storage files (S3, presigned offline with test keys), with look-alike names and free-text mentions as decoys, and a non-ASCII upload name
- converting another annotator's annotation to a draft
- webhooks and project settings
- the organization (invite token), the member list and the API token settings
- Data Manager tabs (their own only, planted in another project, owner or project changed), and tab ids they cannot list, which must answer exactly like a missing tab, in the query or in a form, multipart or JSON body
- the task as an annotator sees it, which must be identical, field for field, whether or not another annotator submitted it
- requeued skipped and postponed tasks, which must come back even after another annotator finished the task, and never once the annotator completed it or lost the assignment

Every denial must be exactly 403 (a tab that is not theirs is 404, because their tab list does not contain it), and the same request is shown to succeed for A or for a manager. A sweep also calls **every other API route** with every method as an annotator. It requires exactly 403, from a URL that resolves to that route. Every check runs with session login, legacy token and JWT.

Every leak test runs a second time with annocrew switched off (`--ds=tests.settings_off`, which is plain Community plus annocrew's tables). There it is a strict expected failure: CI fails if a leak test passes without annocrew, because that would mean it proves nothing.

## Known gaps

These are things annotators can still see, things they cannot do, and things the tests do not cover:

- **Project-level totals.** The home page, the project list and the Data Manager footer show the whole project's task count and progress (for example "Tasks: 9 / 12" or "9 of 12 Tasks"). Project API fields such as the task count and total annotations also cover the whole project. They include other annotators' submissions, so with few annotators one can infer how much the others have done, though not on which tasks or what they wrote. These are counts only, never the tasks or annotations themselves. `queue_total` does not match the annotator's real queue either: upstream counts the project's tasks nobody has finished plus those the annotator worked on, not the tasks assigned to them.
- **Buttons annotators cannot use are still shown**, such as project **Settings**, **Import**, **Export**, **Create Project** and **Invite Members**. They answer 403.
- **Blank columns for annotators.** Their Data Manager shows no annotation results, lead time, completed-at or comment values. The filter menu still offers annotation-derived columns, but those filters and sort orders are ignored.
- **Things annotators cannot do.** They cannot edit their profile on the account page, use interactive ML pre-annotation, or mark ground truth. When they write annotations and drafts they must send JSON, which the labeling screen does.
- **Annotators' tabs are their own.** An annotator does not see the manager's tabs, and managers do not see annotators' tabs. A tab an annotator created on an earlier annocrew version, when tabs were shared, now belongs to that annotator alone.
- **Cloud storage** (S3, GCS, Azure, Redis). Resolving a storage URI is limited to URIs that one of the annotator's assigned tasks holds as a data value. This is tested with S3 presigning offline, but **not** against a real bucket.
- **File checks read the annotator's tasks.** Each file request reads the data of every task assigned to that annotator. This is fine for thousands of tasks per annotator; for far more it would need an index.
- **Not covered:**
  - review workflows, comments and SSO;
  - anything outside the Label Studio API, such as the Django admin, which is for staff only;
  - manager-set webhooks and exports, which carry everyone's work by design.
- **Signed out right after signing in.** Rarely, submitting Label Studio's login form just as the page sends its analytics beacon, about two seconds after it loads, signs you straight out again (plain Label Studio too); sign in again, or set `COLLECT_ANALYTICS=false` to turn the beacon off.
- **One organization.** Label Studio Community 1.23.2 has one working organization: sign-up and invite links are checked against the first organization only ([`users/views.py`](https://github.com/HumanSignal/label-studio/blob/1.23.2/label_studio/users/views.py#L61-L64)), new users join the first one ([`users/functions/common.py`](https://github.com/HumanSignal/label-studio/blob/1.23.2/label_studio/users/functions/common.py#L64-L68), and `label-studio init` in [`server.py`](https://github.com/HumanSignal/label-studio/blob/1.23.2/label_studio/server.py#L172-L178)), and creating another one over the API is off unless `ALLOW_ORGANIZATION_CREATION` is set ([`organizations/api.py`](https://github.com/HumanSignal/label-studio/blob/1.23.2/label_studio/organizations/api.py#L80-L83)), which still lets nobody be invited into it. annocrew is tested with one organization only. Its pages show only the manager's own organization, but its roles are not per organization: a manager is a manager in every organization they belong to. Leave `ALLOW_ORGANIZATION_CREATION` off.
- **Untested set-ups.** MySQL; servers and proxies other than `annocrew start` and the [deployment example](https://github.com/Tianyi-Billy-Ma/annocrew/tree/main/deploy) (uWSGI behind Caddy); serving under a subpath; more than one app server; requests at the same moment on SQLite.
- **Upstream telemetry.** annocrew adds none; all of this comes from Label Studio 1.23.2.
  - With `COLLECT_ANALYTICS` on, which is the default, the login and sign-up pages load Google Analytics and a hidden `labelstud.io/track` iframe that loads more third-party trackers (Google, Facebook, LinkedIn, X, TikTok and others). The pages also send an analytics beacon, and the server sends usage logs of some requests to `tele.labelstud.io`. `COLLECT_ANALYTICS=false` turns all of this off.
  - `COLLECT_ANALYTICS=false` does not turn off the rest. The front end still sends error reports to Sentry; `FRONTEND_SENTRY_DSN=""` stops them. At start-up the server checks PyPI for a newer Label Studio; `LATEST_VERSION_CHECK=false` stops that. The login page's tips still make the server fetch a file from `raw.githubusercontent.com`, and no setting stops that.
  - `annocrew start` does not turn on Label Studio's server-side Sentry reporting, while plain `label-studio start` does. Do not set `SENTRY_DSN` to turn it on: with sentry-sdk 3, which pip installs today, Label Studio 1.23.2 then fails to start.

## Out of scope

Review queues, SSO, dashboards beyond the pages above, billing and telemetry.

## Development

To work on annocrew, install it from source:

```sh
git clone https://github.com/Tianyi-Billy-Ma/annocrew.git && cd annocrew
python3.12 -m venv .venv && . .venv/bin/activate
pip install label-studio==1.23.2 -e '.[test]'
export LABEL_STUDIO_BASE_DATA_DIR="$PWD/.data"
pytest                                                                    # everything, annocrew on
pytest --ds=tests.settings_off tests/test_isolation.py tests/test_setup.py  # annocrew off: every leak test must fail
```

CI ([`.github/workflows/tests.yml`](https://github.com/Tianyi-Billy-Ma/annocrew/blob/main/.github/workflows/tests.yml)) runs on every pull request:

- both suites against label-studio 1.23.2, on SQLite and on PostgreSQL (set `DJANGO_DB=postgresql` and Label Studio's `POSTGRE_*` variables to run them there yourself); on PostgreSQL this includes [`tests/test_concurrency.py`](https://github.com/Tianyi-Billy-Ma/annocrew/blob/main/tests/test_concurrency.py): two managers pressing **Evenly** at once, **Evenly** while assigning and unassigning by hand, each kind of assignment change waiting for the one before it, two annotators taking and submitting a shared task at once, one annotator submitting twice at once, each request on its own database connection;
- a build of the sdist and the wheel, checked with `twine check --strict`, then the wheel installed into a clean virtual environment outside the checkout, as the README's `pip install annocrew` would, on Python 3.10 and 3.13, checking the demo, that the server listens only on 127.0.0.1, and the manager pages;
- a browser walkthrough in Chromium ([`browser/walkthrough.py`](https://github.com/Tianyi-Billy-Ma/annocrew/blob/main/browser/walkthrough.py)): an annotator signs in, presses **Label All Tasks**, submits, moves on, updates an earlier annotation, reaches the end of the queue and filters by ID; then the manager's agreement page must match the numbers computed from the manager's export.

- the [deployment example](https://github.com/Tianyi-Billy-Ma/annocrew/tree/main/deploy), started from its own files with the wheel built from the pull request: the walkthrough through HTTPS, and [`tests/proxy_check.py`](https://github.com/Tianyi-Billy-Ma/annocrew/blob/main/tests/proxy_check.py) through the proxy and straight against the app;
- an upgrade of a team made with annocrew 0.1.0 in the deployment example to the pull request's build, then its backup and restore.

To run the walkthrough yourself, start a fresh demo, then `pip install playwright && playwright install chromium` and `python browser/walkthrough.py`. It changes the demo data. (`BROWSER_CHANNEL=chrome` uses an installed Chrome instead of downloading Chromium.)

A daily scheduled job runs both suites against current upstream `develop`, with `ANNOCREW_ALLOW_UNTESTED_LABEL_STUDIO=1`, and fails when they fail. Its annocrew-off run leaves out `test_convert_annotation_to_draft`, because develop itself now refuses converting another user's submitted annotation (it still allows taking over their skip, which annocrew refuses; [upstream 4167560](https://github.com/HumanSignal/label-studio/commit/4167560d1f5dcf3e1119b003f12a4ca45b41778f)); the run against 1.23.2 keeps it.

## License

Apache-2.0, see [LICENSE](https://github.com/Tianyi-Billy-Ma/annocrew/blob/main/LICENSE). annocrew contains no Label Studio code. It imports and wraps parts of the installed Label Studio package, which is also Apache-2.0.

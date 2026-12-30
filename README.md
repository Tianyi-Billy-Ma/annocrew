# annocrew

annocrew adds three team features to [Label Studio](https://github.com/HumanSignal/label-studio) Community Edition:

- **Task assignment.** A manager assigns tasks to annotators by hand, or evenly with N annotators per task.
- **Annotator isolation.** Annotators see only the tasks assigned to them, and only their own annotations and drafts, even on tasks they share with others.
- **Inter-annotator agreement.** Agreement is reported per project, per annotator pair and per label, with CSV export.

annocrew is an add-on. It runs Label Studio with its own Django settings module and does not fork or rebuild it. Annotators keep the normal labeling screen. Managers get a few plain pages for assignment, progress and agreement.

> annocrew is an independent project. It is **not affiliated with or endorsed by HumanSignal**, the makers of Label Studio. "Label Studio" is their name. annocrew only builds on the Apache-2.0 open-source edition.

Status: early MVP. Read [Known gaps](#known-gaps) before you rely on isolation.

## Supported Label Studio version

| Label Studio | Status |
| --- | --- |
| **1.23.2** (`pip install label-studio==1.23.2`) | **Supported.** Every pull request runs the full test suite against it, with the add-on on and off. |
| Current `develop` | Tested daily in CI. It may break without notice. |
| Anything else | Untested. annocrew checks at start-up that the hooks and functions it relies on exist, and refuses to start if one is missing. It never trusts the version number. |

## Install and try the demo

You need Python 3.11 or newer. While this repository is private, you also need the [GitHub CLI](https://cli.github.com/), signed in to an account with access.

```sh
gh repo clone Tianyi-Billy-Ma/annocrew && cd annocrew
python3 -m venv .venv && . .venv/bin/activate
pip install label-studio==1.23.2
pip install .

export LABEL_STUDIO_BASE_DATA_DIR="$PWD/demo-data"   # the database and uploads go here
annocrew demo                                         # 1 manager, 3 annotators, 12 made-up texts
annocrew start --no-browser --internal-host 127.0.0.1 --port 8080
```

Then open http://localhost:8080. All demo users share the published password `annocrew-demo`, so the demo server listens on 127.0.0.1 only and other machines cannot reach it:

- `manager@example.com` (manager)
- `annotator1@example.com`, `annotator2@example.com`, `annotator3@example.com` (annotators)

To see isolation, sign in as two annotators in two separate browser profiles, since sessions are per browser. Each annotator sees only their own tasks, and neither sees the other's annotations on the tasks they share.

`annocrew` takes the same arguments as the `label-studio` command (`annocrew start`, `annocrew user ...`, and so on). It only selects annocrew's settings (`DJANGO_SETTINGS_MODULE=annocrew.settings`). Running `label-studio` directly starts plain Label Studio **without** isolation.

**For a real team**, do not use the demo users. Run behind HTTPS, and choose who can reach the server. `--internal-host 0.0.0.0` listens on every network interface.

## Using it

**Roles.** The organization's creator and Django superusers are always managers. Everyone else starts as an **annotator**. Promote or demote people on the annocrew page (**Projects & team**).

**Sign-up needs the invite link.** annocrew turns on Label Studio's `DISABLE_SIGNUP_WITHOUT_LINK` by default, so a stranger cannot create an account on your server. A manager shares the invite link from Label Studio's organization page. To allow open sign-up again, set the environment variable `DISABLE_SIGNUP_WITHOUT_LINK=false`.

**Finding the pages.** Managers see a **Team: assign & agreement** button in the bottom-right corner of every Label Studio page. It opens `/annocrew/`.

- **Assign & progress** (`/annocrew/projects/<id>/`): shows, per annotator, how many tasks are assigned, submitted, skipped and remaining.
  - **Evenly**: tops every task up to N of the *ticked* annotators, always picking the least-loaded one. People already on a task who are not ticked stay on it but do not count toward N. It never removes assignments, so you can run it again after importing more tasks.
  - **By hand**: tick tasks, then assign them to the ticked annotators or unassign them. Only annotators can be assigned. The table shows the first 500 tasks; use **Evenly** for larger projects.
  - **Unassigning keeps the work.** The page says how many submitted annotations were on the unassigned tasks. Until the task is assigned again, that work is not shown to its author, and it is not counted in progress or agreement.
- **Agreement** (`/annocrew/projects/<id>/agreement/`): one section per labeling control, plus **Download CSV**. The CSV columns are `control, type, scope, annotator_a, annotator_b, label, n, metric, value, note`.

**Annotators** work as usual. They open the project, then use **Label All Tasks** or click a task. The Data Manager lists only their tasks.

## Agreement: what is computed

Agreement uses each annotator's latest submitted annotation on each task assigned to them. Skipped (cancelled) annotations are left out. The type of each control comes from the project's label config.

| Control in the label config | Metrics |
| --- | --- |
| Single-choice `Choices` | <ul><li>Per pair: percent agreement and Cohen's kappa.</li><li>Project: mean pairwise kappa, and Krippendorff's alpha (nominal, which handles missing annotations).</li><li>Per label: percent and kappa of "this label vs the rest".</li></ul>An empty choice counts as no answer from that annotator. |
| `Labels` (text spans) and `RectangleLabels` | <ul><li>Pairwise F1 at an IoU threshold (default 0.5, adjustable).</li><li>Regions match one-to-one, highest IoU first, and only with the same label.</li><li>Per label: F1.</li></ul>An annotator who submitted the task but drew nothing for the control counts as "no regions", not as missing. |
| Anything else: multiple-choice `Choices` (even if everyone picks one label), text areas, ratings, polygons, HyperText spans, rotated rectangles, and so on | Shown as **not supported**. No number is better than a wrong one. |

Stored results are treated as untrusted. If an annotation cannot be read for a control (a missing coordinate, `NaN`, text where a number belongs, two choices in a single-choice control, and so on), it is skipped for that control and listed on the page and in the CSV. One bad annotation does not take the page down.

Edge cases are shown as such:

- With only one annotator per task, the page says "needs at least two annotators on the same task".
- With no variance (everyone always picks the same label), kappa and alpha are **undefined**, not 1 or 0.
- The project-level kappa says how many pairs it averages.

The metrics are tested against published worked examples and against established libraries on random data with missing values ([`tests/test_agreement.py`](tests/test_agreement.py)):

- Cohen's kappa: the Wikipedia worked example (κ = 0.4), and scikit-learn's `cohen_kappa_score`.
- Krippendorff's alpha: Krippendorff's 2011 nominal example (α = 0.743), and the `krippendorff` package.

## How isolation works

Most of it uses settings Label Studio already reads:

- `TASK_MIXIN`: an annotator can see a task only if it is assigned to them.
- `ANNOTATION_MIXIN`: annotators get only their own annotations.
- `DATA_MANAGER_CHECK_ACTION_PERMISSION`: Data Manager bulk actions are for managers only.
- `MIDDLEWARE`: annocrew's middleware ([`annocrew/middleware.py`](annocrew/middleware.py)) does several jobs:
  - **Allow-list of API views.** It lists the API views an annotator may call, and with which methods. Everything else returns 403 for annotators: project settings, import, export and export snapshots, storages, webhooks, ML, members, predictions. Routes upstream adds later stay closed until someone reviews them and adds them to the list.
  - **Writes to annotations and drafts.** These must be to the annotator's own task and their own work.
    - On create, `completed_by` is always the requester.
    - `completed_by`, `user`, `updated_by`, `task` and `project` may only carry their true value.
    - `ground_truth` is for managers.
    - `parent_annotation` and `parent_prediction` must point to the same task.
    - Any other field is dropped.
  - **Files.** It checks uploaded files, local-storage files and cloud-storage URI resolution against the annotator's assigned tasks.
  - **Response trimming.** For annotators:
    - the organization API leaves out the invite token and member ids;
    - the project API blanks the task-data login and password;
    - the user list contains only themselves.
  - **Managers' link.** It adds the button that opens the annocrew pages.
- `DISABLE_SIGNUP_WITHOUT_LINK`: on by default (see above).
- `ROOT_URLCONF` and `INSTALLED_APPS`: add annocrew's pages and its two tables (`Manager`, `Assignment`).

annocrew's own pages check CSRF tokens. Label Studio's `DisableCSRF` middleware turns that check off for views unless they ask for it, and annocrew's views ask for it.

### Upstream code replaced: 5 functions

Upstream has no per-user hook at these points. Each one is wrapped in [`annocrew/patches.py`](annocrew/patches.py), and the original is still called:

1. `data_manager.managers.PreparedTaskManager.only_filtered` is where the Data Manager task list starts. So do its counts, next task, label-stream history, bulk actions and tab exports. The wrapper keeps only the annotator's assigned tasks. It also ignores their filters and sort orders on columns computed from other people's annotations, so those columns cannot be used to probe.
2. `data_manager.serializers.DataManagerTaskSerializer.to_representation` builds task rows (Data Manager list, task detail, next task). An annotator gets an **allow-list** of fields, with their own annotations, drafts and counts only. Every other field is blanked, so fields upstream adds later stay closed.
3. `data_manager.api.TaskPagination.paginate_totals_queryset`: the Data Manager footer counts only the annotator's own annotations.
4. `tasks.api.AnnotationsListAPI.get_queryset`: a shared task's annotation list shows only the annotator's own annotations.
5. `tasks.api.AnnotationDraftListAPI.get_queryset`: the same for drafts.

### What the tests prove

[`tests/test_isolation.py`](tests/test_isolation.py) builds a project with a manager, annotators A and B, and tasks assigned to A, to B, to both, and to nobody. It checks that B cannot read, change or forge A's work through any of these:

- task detail, change and delete
- the Data Manager list, its counts, its filters and its fields
- next task
- annotation list, detail, change, delete and create
- forged `completed_by`, `updated_by`, `task`, `project`, `ground_truth`, `parent_annotation` and `parent_prediction`
- drafts, including forged `user`, `task` and `annotation`
- predictions and bulk actions
- export and export snapshots
- uploaded and local-storage files
- webhooks and project settings
- the organization (invite token) and the member list
- Data Manager tabs

Wherever possible, the same request is shown to succeed for A or for a manager, so a 404 for some other reason cannot pass as "denied". A sweep also calls **every other API route** with every method as an annotator. It requires exactly 403, from a URL that resolves to that route. Every check runs with session login, legacy token and JWT.

Every leak test runs a second time with annocrew switched off (`--ds=tests.settings_off`, which is plain Community plus annocrew's tables). There it is a strict expected failure: CI fails if a leak test passes without annocrew, because that would mean it proves nothing.

## Known gaps

These are things annotators can still see, things they cannot do, and things the tests do not cover:

- **Project-level totals.** The project list and the Data Manager footer show the whole project's task count (for example "Tasks: 9 / 12"). Project API fields such as the task count and total annotations also cover the whole project. These are counts only, never the tasks or annotations themselves.
- **Shared Data Manager tabs.** In Label Studio Community, tabs belong to the project, so annotators see the names and filters of tabs a manager made. An annotator can create a project's first tab if there is none, because the Data Manager does that on first load, but cannot add to or change existing tabs. Column and filter changes an annotator makes in the UI are not saved.
- **Blank columns for annotators.** Their Data Manager shows no annotation results, lead time, completed-at or comment values. It also ignores filters and sorting on annotation-derived columns.
- **Things annotators cannot do.** They cannot edit their profile on the account page, use interactive ML pre-annotation, create their own Data Manager tabs, or mark ground truth. When they write annotations and drafts they must send JSON, which the labeling screen does.
- **Cloud storage** (S3, GCS, Azure, Redis). Resolving a storage URI is limited to URIs the annotator's own task references. This is in the code but has **not** been tested against a real bucket.
- **Uploaded files with non-ASCII names.** Annotators are refused even for their own tasks, because the check matches the file path in the stored task data. This makes the feature less usable but does not leak anything.
- **Not covered:**
  - review workflows, comments and SSO;
  - anything outside the Label Studio API, such as the Django admin, which is for staff only;
  - manager-set webhooks and exports, which carry everyone's work by design.
- **Upstream telemetry.** annocrew adds none. Label Studio's front end sends error reports to Sentry, which the browser check showed. The server checks PyPI for a newer version at start-up. Label Studio has its own analytics setting, `COLLECT_ANALYTICS`.

## Out of scope

Review queues, SSO, dashboards beyond the pages above, billing and telemetry.

## Development

```sh
pip install label-studio==1.23.2 -e '.[test]'
export LABEL_STUDIO_BASE_DATA_DIR="$PWD/.data"
pytest                                                                    # everything, annocrew on
pytest --ds=tests.settings_off tests/test_isolation.py tests/test_setup.py  # annocrew off: every leak test must fail
```

CI ([`.github/workflows/tests.yml`](.github/workflows/tests.yml)) runs on every pull request:

- both suites against label-studio 1.23.2;
- a fresh install that follows this README's commands, checking the demo, that the server listens only on 127.0.0.1, and the manager pages.

A daily job runs both suites against current upstream `develop` and is allowed to fail.

## License

Apache-2.0, see [LICENSE](LICENSE). annocrew contains no Label Studio code. It imports and wraps parts of the installed Label Studio package, which is also Apache-2.0.

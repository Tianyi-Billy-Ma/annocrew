# annocrew

Team features for [Label Studio](https://github.com/HumanSignal/label-studio) Community Edition:

- **Task assignment**: a manager assigns tasks to annotators by hand, or evenly with N annotators per task.
- **Annotator isolation**: an annotator sees only the tasks assigned to them, and only their own annotations and drafts, even on tasks shared with other annotators.
- **Inter-annotator agreement**: per project, per annotator pair and per label, with CSV export.

annocrew is an add-on: it runs Label Studio with its own Django settings module and does not fork or rebuild Label Studio. Annotators keep using the normal labeling screen. Managers get a few plain pages for assignment, progress and agreement.

> annocrew is an independent project. It is **not affiliated with or endorsed by HumanSignal**, the makers of Label Studio. "Label Studio" is their name; annocrew only builds on the Apache-2.0 open-source edition.

Status: early MVP. Read [Known gaps](#known-gaps) before you rely on isolation.

## Supported Label Studio version

| Label Studio | Status |
| --- | --- |
| `develop` at [`9ad2207`](https://github.com/HumanSignal/label-studio/commit/9ad2207fd3239ffde830a89e26133038f83f0f02) (1.24.0.dev0, 2026-12-29) | **Supported and tested.** The pin is in [`UPSTREAM_COMMIT`](UPSTREAM_COMMIT). |
| Current `develop` | Tested daily in CI; may break without notice. |
| **1.23.2 (the current PyPI release) and older** | **Not supported.** annocrew refuses to start on it. |

**Why not 1.23.2.** Most people install the PyPI release, so this matters. 1.23.2 lacks upstream's "own work" hooks (`AnnotationMixin.restricted_to_own_work` / `restrict_to_own_work`, added to `develop` later). The full test suite was run against 1.23.2. Everything passes except two leaks: on a task shared by two annotators, each can list the other's annotations (`GET /api/tasks/<id>/annotations/`) and drafts (`GET /api/tasks/<id>/drafts`). Closing them would take two more wrapped upstream functions, `tasks.api.AnnotationsListAPI.get_queryset` and `tasks.api.AnnotationDraftListAPI.get_queryset` (five in total), plus a second CI job. That has not been done. The PyPI wheel for `develop` does not exist yet, so annocrew installs a build of the pinned commit (see below).

## Install and try the demo

You need Python 3.11 or newer, and (while this repository is private) the [GitHub CLI](https://cli.github.com/) signed in to an account with access.

```sh
gh repo clone Tianyi-Billy-Ma/annocrew && cd annocrew
python3 -m venv .venv && . .venv/bin/activate

# 1. Label Studio at the pinned commit, front end included. The build is an unmodified upstream
#    build made by this repo's CI (.github/workflows/upstream-wheel.yml), with upstream's locked
#    requirements.
gh release download "upstream-$(cat UPSTREAM_COMMIT)" -D ls-build
pip install -r ls-build/requirements.txt ls-build/label_studio-*.whl

# 2. annocrew
pip install .

# 3. Demo data: one manager, three annotators, twelve made-up texts, two annotators per task
export LABEL_STUDIO_BASE_DATA_DIR="$PWD/demo-data"   # database and uploads go here
annocrew demo

# 4. Run it (same environment variable), then open http://localhost:8080
annocrew start --no-browser --port 8080
```

The demo prints its logins. All demo users share the password `annocrew-demo`:

- `manager@example.com` (manager)
- `annotator1@example.com`, `annotator2@example.com`, `annotator3@example.com` (annotators)

To see isolation, sign in as two annotators in two separate browser profiles (sessions are per browser). Each annotator sees only their own tasks, and neither sees the other's annotations on the tasks they share.

`annocrew` takes the same arguments as the `label-studio` command (`annocrew start`, `annocrew user ...`, and so on). It just selects annocrew's settings (`DJANGO_SETTINGS_MODULE=annocrew.settings`). Running `label-studio` directly starts plain Label Studio **without** isolation.

## Using it

**Roles.** The organization's creator and Django superusers are always managers. Everyone else, including people who sign up through an invite link, starts as an **annotator**. Promote or demote people on the annocrew page (**Projects & team**).

**Where the pages are.** Managers see a **Team: assign & agreement** button in the bottom-right corner of every Label Studio page. It opens `/annocrew/`.

- **Assign & progress** (`/annocrew/projects/<id>/`):
  - Per annotator: tasks assigned, submitted, skipped and remaining.
  - **Evenly**: tops every task up to N of the checked annotators, always picking the least-loaded one. It never removes assignments, so you can run it again after importing more tasks.
  - **By hand**: tick tasks, then assign them to the checked annotators or unassign them. The table shows the first 500 tasks; use **Evenly** for larger projects.
- **Agreement** (`/annocrew/projects/<id>/agreement/`): one section per labeling control, plus **Download CSV** (columns `control, type, scope, annotator_a, annotator_b, label, n, metric, value, note`).

**Annotators** work as usual: they open the project, use **Label All Tasks** or click a task. The Data Manager lists only their tasks.

## Agreement: what is computed

Each annotator's latest submitted annotation per task is used. Skipped (cancelled) annotations are left out.

| Results | Metrics |
| --- | --- |
| Single-choice classification (`Choices`) | Percent agreement and Cohen's kappa per pair, mean pairwise kappa, Krippendorff's alpha (nominal, handles missing annotations). Per label: percent and kappa of "this label vs the rest". |
| Text spans (`Labels` on `Text`) and rectangles (`RectangleLabels`) | Pairwise F1 at an IoU threshold (default 0.5, adjustable). Regions match one-to-one, highest IoU first, and only with the same label. Per label: F1. A submitted annotation with no regions for a control counts as "no regions", not as missing. |
| Anything else (multi-choice, text areas, ratings, rotated rectangles, HyperText spans, polygons, ...) | Shown as **not supported**. No number rather than a wrong one. |

Edge cases are shown as such:

- One annotator per task: "needs at least two annotators on the same task".
- No variance (everyone always picks the same label): kappa and alpha are **undefined**, not 1 or 0.
- The project-level kappa says how many pairs it averages.

The metrics are tested against published worked examples (Cohen's kappa from the Wikipedia worked example, κ = 0.4; Krippendorff's 2011 nominal example, α = 0.743) and against scikit-learn's `cohen_kappa_score` and the `krippendorff` package on random data with missing values. See [`tests/test_agreement.py`](tests/test_agreement.py).

## How isolation works

Most of it goes through settings and hooks Label Studio already offers:

- `TASK_MIXIN`: a task is visible to an annotator only if it is assigned to them.
- `ANNOTATION_MIXIN`: annotators get only their own annotations and drafts (`restricted_to_own_work`).
- `DATA_MANAGER_CHECK_ACTION_PERMISSION`: Data Manager bulk actions are for managers only.
- `MIDDLEWARE`: an **allow-list** of the API views an annotator may call, and with which methods ([`annocrew/middleware.py`](annocrew/middleware.py)). Everything else is 403 for annotators, including project settings, import, export and export snapshots, storages, webhooks, ML, members and predictions. Routes upstream adds later stay closed until someone reviews them and adds them to the list. The same middleware checks uploaded files (`/data/upload/...`), local-storage files and cloud-storage URI resolution against the annotator's assigned tasks. It also adds the managers' link.
- `ROOT_URLCONF`, `INSTALLED_APPS`: annocrew's pages and its two tables (`Manager`, `Assignment`).

### Upstream code replaced: 3 functions

Upstream has no per-user hook for these. Each one is wrapped (the original is still called) in [`annocrew/patches.py`](annocrew/patches.py):

1. `data_manager.managers.PreparedTaskManager.only_filtered`: the starting point of the Data Manager task list, its counts, next task, label-stream history, bulk actions and tab exports. It keeps only the annotator's assigned tasks, and ignores their filters and sort orders on columns computed from other people's annotations, so those cannot be used to probe.
2. `data_manager.serializers.DataManagerTaskSerializer.to_representation`: in task rows (Data Manager list, task detail, next task), an annotator gets only their own annotations, annotator entry and counts. Columns computed from everyone's work (annotation results, lead time, completed at, agreement, updated by) are blanked.
3. `data_manager.api.TaskPagination.paginate_totals_queryset`: the Data Manager footer counts only the annotator's own annotations.

### What the tests prove

[`tests/test_isolation.py`](tests/test_isolation.py) builds a project with a manager, annotators A and B, and tasks assigned to A, to B, to both, and to nobody. It checks that B cannot read or change A's work through:

- task detail, change and delete
- the Data Manager list, its counts and its filters
- next task
- annotation list, detail, change, delete and create on A's task
- drafts and predictions
- bulk actions
- export and export snapshots (list, create, detail, download)
- uploaded task files and local-storage files
- webhooks, project settings and the data-column endpoint
- Data Manager tabs

A sweep also calls **every other API route** with every method as an annotator and expects 401, 403, 404 or 405.

Every check runs with session login, legacy token and JWT. Managers must still see everything, and annotators must keep their own work.

Each leak test is run a second time with annocrew switched off (`--ds=tests.settings_off`: plain Community plus annocrew's tables). There it is a strict expected failure: CI fails if a leak test passes without annocrew, because that would mean it proves nothing.

## Known gaps

Still visible to annotators, or not covered:

- **Project-level totals.** The project list and the Data Manager footer show the project's total task count (for example "Tasks: 9 / 12"). Project API fields such as task number and total annotation counts cover the whole project. These are counts only, never the tasks or annotations themselves.
- **Shared Data Manager tabs.** Tabs belong to the project in Label Studio Community, so annotators see the tab names and filters a manager made. An annotator can create the first tab of a project with none (the Data Manager does that on first load), but cannot add to or change existing tabs. Column and filter changes an annotator makes in the UI are therefore not saved.
- **Blank columns for annotators.** Their Data Manager shows no annotation-results, lead-time or completed-at values, and ignores filters and sorting on annotation-derived columns.
- **Cloud storage** (S3, GCS, Azure, Redis): resolving a storage URI through a task is limited to URIs that the annotator's own task references. This is closed in code but has **not** been tested against a real bucket.
- **Uploaded files with non-ASCII names**: annotators are refused even for their own tasks, because the check matches the file path in the stored task data. This is a usability gap, not a leak.
- **Things annotators cannot do**: edit their profile on the account page, use interactive ML pre-annotation, or create their own Data Manager tabs. These endpoints are not on the allow-list yet.
- **Not covered**: review workflows, comments, SSO, and anything outside the Label Studio API, such as the Django admin, which is for staff only. Webhooks and exports set up by managers carry everyone's work, by design.
- **Upstream telemetry**: annocrew adds none. Label Studio's own front end reports errors to Sentry, and Label Studio has its own analytics setting (`COLLECT_ANALYTICS`).

## What is out of scope

Review queues, SSO, dashboards beyond the pages above, billing and telemetry.

## Development

```sh
pip install -e '.[test]'           # after installing the pinned Label Studio build as above
export LABEL_STUDIO_BASE_DATA_DIR="$PWD/.data"
pytest                             # everything, annocrew on
pytest --ds=tests.settings_off tests/test_isolation.py   # annocrew off: every leak test must fail
```

CI ([`.github/workflows/tests.yml`](.github/workflows/tests.yml)) runs both against the pinned build on every pull request. A daily job runs them against current upstream `develop` and is allowed to fail. To move the pin, change [`UPSTREAM_COMMIT`](UPSTREAM_COMMIT): [`upstream-wheel.yml`](.github/workflows/upstream-wheel.yml) then builds that commit, front end included, and attaches it to a release named `upstream-<sha>`.

## License

Apache-2.0, see [LICENSE](LICENSE). annocrew contains no Label Studio code; it imports and wraps parts of the installed Label Studio package, which is also Apache-2.0.

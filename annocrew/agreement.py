"""Inter-annotator agreement computed from existing annotations.

Supported: single-choice classification (percent agreement, Cohen's kappa, Krippendorff's alpha,
nominal) and text spans / rectangles (pairwise F1 at an IoU threshold, same label required).
Anything else is reported as not supported instead of producing a number.
"""

from collections import Counter, defaultdict
from itertools import combinations

SPAN_TYPES = {'labels', 'hypertextlabels'}
RECT_TYPES = {'rectanglelabels'}


# --- metrics on plain data ---------------------------------------------------------------------


def percent_agreement(pairs):
    """`pairs`: list of (label_a, label_b). Fraction equal, or None if empty."""
    return sum(a == b for a, b in pairs) / len(pairs) if pairs else None


def cohen_kappa(pairs):
    """Cohen's kappa for two raters; None when undefined (no items, or chance agreement is 1)."""
    if not pairs:
        return None
    n = len(pairs)
    po = sum(a == b for a, b in pairs) / n
    ca, cb = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    pe = sum(ca[k] * cb[k] for k in ca) / (n * n)
    return None if pe == 1 else (po - pe) / (1 - pe)


def krippendorff_alpha_nominal(units):
    """`units`: list of lists of values given to one unit by different coders (missing ones left out).
    Units with fewer than two values are not pairable and are ignored. None when undefined."""
    o = Counter()  # coincidence matrix
    for values in units:
        m = len(values)
        if m < 2:
            continue
        for i, c in enumerate(values):
            for j, k in enumerate(values):
                if i != j:
                    o[c, k] += 1 / (m - 1)
    n_c = Counter()
    for (c, _), v in o.items():
        n_c[c] += v
    n = sum(n_c.values())
    if n <= 1:
        return None
    d_o = sum(v for (c, k), v in o.items() if c != k)
    d_e = sum(n_c[c] * n_c[k] for c in n_c for k in n_c if c != k) / (n - 1)
    return None if d_e == 0 else 1 - d_o / d_e


def span_iou(a, b):
    inter = max(0, min(a[1], b[1]) - max(a[0], b[0]))
    union = (a[1] - a[0]) + (b[1] - b[0]) - inter
    return inter / union if union > 0 else 0.0


def rect_iou(a, b):
    """a, b: (x, y, w, h)."""
    ix = max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = a[2] * a[3] + b[2] * b[3] - inter
    return inter / union if union > 0 else 0.0


def match_counts(items_a, items_b, iou, threshold):
    """Greedy one-to-one matching by highest IoU; items are (label, geometry). Returns (tp, fp, fn)."""
    candidates = sorted(
        (
            (iou(ga, gb), i, j)
            for i, (la, ga) in enumerate(items_a)
            for j, (lb, gb) in enumerate(items_b)
            if la == lb
        ),
        reverse=True,
    )
    used_a, used_b, tp = set(), set(), 0
    for score, i, j in candidates:
        if score < threshold:
            break
        if i not in used_a and j not in used_b:
            used_a.add(i)
            used_b.add(j)
            tp += 1
    return tp, len(items_a) - tp, len(items_b) - tp


def f1(tp, fp, fn):
    return None if tp + fp + fn == 0 else 2 * tp / (2 * tp + fp + fn)


# --- from Label Studio results -------------------------------------------------------------------


def _region(item):
    v = item.get('value', {})
    labels = v.get(item['type']) or []
    if item['type'] in SPAN_TYPES:
        if 'start' not in v or 'end' not in v or not isinstance(v['start'], int):
            return None  # hypertext spans use xpath offsets: not supported
        return [(label, (v['start'], v['end'])) for label in labels]
    # shortcut: rotation is ignored; rotated boxes are reported as not supported below
    return [(label, (v['x'], v['y'], v['width'], v['height'])) for label in labels]


def compute(annotations, iou_threshold=0.5):
    """`annotations`: iterable of (task_id, annotator, result list); a later entry for the same
    task and annotator replaces an earlier one. Returns one dict per control (from_name)."""
    latest = {}
    for task_id, who, result in annotations:
        latest[task_id, who] = result or []

    controls = defaultdict(lambda: {'type': None, 'values': {}, 'unsupported': None})
    for (task_id, who), result in latest.items():
        seen = defaultdict(list)
        for item in result:
            if not isinstance(item, dict) or 'from_name' not in item or 'type' not in item:
                continue
            seen[item['from_name']].append(item)
        for name, items in seen.items():
            c = controls[name]
            kind = items[0]['type']
            if c['type'] not in (None, kind):
                c['unsupported'] = 'mixed result types'
            c['type'] = kind
            c['values'][task_id, who] = items

    annotated = defaultdict(set)
    for task_id, who in latest:
        annotated[task_id].add(who)
    return [_control_report(name, c, iou_threshold, annotated) for name, c in sorted(controls.items())]


def _control_report(name, c, threshold, annotated):
    kind = c['type']
    report = {'control': name, 'type': kind, 'supported': False, 'reason': None, 'metric': None,
              'overall': {}, 'pairs': [], 'labels': []}  # fmt: skip
    if c['unsupported']:
        report['reason'] = c['unsupported']
        return report
    by_task = defaultdict(dict)
    for (task_id, who), items in c['values'].items():
        by_task[task_id][who] = items
    annotators = sorted({who for (_, who) in c['values']}, key=str)

    if kind == 'choices':
        values = {}
        for key, items in c['values'].items():
            choices = [ch for item in items for ch in item.get('value', {}).get('choices', [])]
            if len(choices) != 1:
                report['reason'] = 'multiple choices per item (only single-choice is supported)'
                return report
            values[key] = choices[0]
        report.update(supported=True, metric='kappa')
        return _choices_report(report, values, by_task, annotators)

    if kind in SPAN_TYPES | RECT_TYPES:
        regions = {}
        for key, items in c['values'].items():
            if kind in RECT_TYPES and any(item.get('value', {}).get('rotation', 0) for item in items):
                report['reason'] = 'rotated rectangles are not supported'
                return report
            found = [_region(item) for item in items]
            if any(r is None for r in found):
                report['reason'] = 'spans without character offsets are not supported'
                return report
            regions[key] = [r for rs in found for r in rs]
        # a submitted annotation without regions for this control means "nothing here", not "missing"
        for task_id in list(by_task):
            for who in annotated[task_id] - set(by_task[task_id]):
                by_task[task_id][who] = []
                regions[task_id, who] = []
        report.update(supported=True, metric='f1')
        iou = span_iou if kind in SPAN_TYPES else rect_iou
        return _regions_report(report, regions, by_task, annotators, iou, threshold)

    report['reason'] = f'"{kind}" results are not supported'
    return report


def _pairs_of(by_task, a, b):
    return [t for t, whos in by_task.items() if a in whos and b in whos]


def _need_two(report):
    report['reason'] = 'needs at least two annotators on the same task'
    return report


def _choices_report(report, values, by_task, annotators):
    all_pairs, labels = [], sorted({v for v in values.values()})
    for a, b in combinations(annotators, 2):
        pairs = [(values[t, a], values[t, b]) for t in _pairs_of(by_task, a, b)]
        if pairs:
            all_pairs.append(pairs)
            report['pairs'].append({'a': a, 'b': b, 'n': len(pairs),
                                    'percent': percent_agreement(pairs), 'kappa': cohen_kappa(pairs)})  # fmt: skip
    if not all_pairs:
        return _need_two(report)
    flat = [p for pairs in all_pairs for p in pairs]
    units = [[values[t, w] for w in whos] for t, whos in by_task.items()]
    kappas = [p['kappa'] for p in report['pairs'] if p['kappa'] is not None]
    report['overall'] = {
        'n_tasks': sum(len(u) >= 2 for u in units),
        'percent': percent_agreement(flat),
        'kappa': sum(kappas) / len(kappas) if kappas else None,  # mean over pairs where kappa is defined
        'kappa_pairs': f'{len(kappas)} of {len(report["pairs"])}',
        'alpha': krippendorff_alpha_nominal(units),
    }
    for label in labels:
        binary = [(x == label, y == label) for x, y in flat]
        report['labels'].append({'label': label, 'n': len(binary),
                                 'percent': percent_agreement(binary), 'kappa': cohen_kappa(binary)})  # fmt: skip
    return report


def _regions_report(report, regions, by_task, annotators, iou, threshold):
    totals, per_label = Counter(), defaultdict(Counter)
    for a, b in combinations(annotators, 2):
        tasks = _pairs_of(by_task, a, b)
        if not tasks:
            continue
        pair = Counter()
        for t in tasks:
            ra, rb = regions[t, a], regions[t, b]
            pair.update(dict(zip(('tp', 'fp', 'fn'), match_counts(ra, rb, iou, threshold))))
            for label in {lab for lab, _ in ra + rb}:
                la = [r for r in ra if r[0] == label]
                lb = [r for r in rb if r[0] == label]
                per_label[label].update(dict(zip(('tp', 'fp', 'fn'), match_counts(la, lb, iou, threshold))))
        totals.update(pair)
        report['pairs'].append({'a': a, 'b': b, 'n': len(tasks), 'f1': f1(pair['tp'], pair['fp'], pair['fn'])})
    if not report['pairs']:
        return _need_two(report)
    report['overall'] = {'n_tasks': sum(len(w) >= 2 for w in by_task.values()), 'iou_threshold': threshold,
                         'f1': f1(totals['tp'], totals['fp'], totals['fn'])}  # fmt: skip
    for label, cnt in sorted(per_label.items()):
        report['labels'].append({'label': label, 'n': cnt['tp'] + cnt['fp'] + cnt['fn'],
                                 'f1': f1(cnt['tp'], cnt['fp'], cnt['fn'])})  # fmt: skip
    return report


def project_annotations(project):
    """(task_id, annotator email, result) for the project's submitted, non-skipped annotations."""
    from tasks.models import Annotation

    rows = Annotation.objects.filter(project=project, was_cancelled=False, completed_by__isnull=False)
    return rows.order_by('id').values_list('task_id', 'completed_by__email', 'result')


CSV_HEADER = ['control', 'type', 'scope', 'annotator_a', 'annotator_b', 'label', 'n', 'metric', 'value', 'note']


def csv_rows(reports):
    for r in reports:
        base = [r['control'], r['type']]
        if not r['supported'] or not r['overall']:
            yield base + ['project', '', '', '', '', '', '', r['reason']]
            continue
        for metric, value in r['overall'].items():
            if metric not in ('n_tasks', 'iou_threshold', 'kappa_pairs'):
                note = f'mean over {r["overall"]["kappa_pairs"]} pairs' if metric == 'kappa' and value is not None else ''
                yield base + ['project', '', '', '', r['overall']['n_tasks'], metric, _num(value), note or _note(value)]
        for p in r['pairs']:
            for metric in ('percent', 'kappa', 'f1'):
                if metric in p:
                    yield base + ['pair', p['a'], p['b'], '', p['n'], metric, _num(p[metric]), _note(p[metric])]
        for lab in r['labels']:
            for metric in ('percent', 'kappa', 'f1'):
                if metric in lab:
                    yield base + ['label', '', '', lab['label'], lab['n'], metric, _num(lab[metric]), _note(lab[metric])]


def _num(value):
    return '' if value is None else f'{value:.4f}'


def _note(value):
    return 'undefined (no variance or no items)' if value is None else ''

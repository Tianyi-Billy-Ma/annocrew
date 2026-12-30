"""Inter-annotator agreement computed from existing annotations.

Supported: single-choice classification (percent agreement, Cohen's kappa, Krippendorff's alpha,
nominal) and text spans (Labels on Text) / rectangles (pairwise F1 at an IoU threshold, same label
required, largest one-to-one matching).
Anything else is reported as not supported instead of producing a number.
"""

import math
from collections import Counter, defaultdict
from itertools import combinations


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
    return inter / union if union > 0 else float(a == b)  # zero-length: only the identical one matches


def rect_iou(a, b):
    """a, b: (x, y, w, h)."""
    ix = max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = a[2] * a[3] + b[2] * b[3] - inter
    return inter / union if union > 0 else float(tuple(a) == tuple(b))


def match_counts(items_a, items_b, iou, threshold):
    """Largest one-to-one matching of same-label items with IoU >= threshold (augmenting paths), so
    true positives are as many as possible. Items are (label, geometry). Returns (tp, fp, fn)."""
    edges = [[j for j, (lb, gb) in enumerate(items_b) if la == lb and iou(ga, gb) >= threshold] for la, ga in items_a]
    owner = {}  # b index -> a index

    def augment(i, seen):
        for j in edges[i]:
            if j not in seen:
                seen.add(j)
                if j not in owner or augment(owner[j], seen):
                    owner[j] = i
                    return True
        return False

    tp = sum(augment(i, set()) for i in range(len(items_a)))
    return tp, len(items_a) - tp, len(items_b) - tp


def f1(tp, fp, fn):
    return None if tp + fp + fn == 0 else 2 * tp / (2 * tp + fp + fn)


# --- from Label Studio results -------------------------------------------------------------------
# Stored results are untrusted (any annotator can send any JSON): every value is checked, and an
# annotation that cannot be read is skipped for that control and listed, never fatal.

SUPPORTED = {'choices', 'labels', 'rectanglelabels'}


class _Bad(Exception):
    pass


class _Unsupported(Exception):
    pass


def controls_from_config(label_config):
    """{control name: kind} from a label config. kind is the tag name in lower case, or
    'choices-multiple' for a Choices tag that allows more than one choice."""
    from defusedxml.ElementTree import fromstring

    try:
        root = fromstring(label_config or '<View/>')
    except Exception:
        return {}
    objects = {el.get('name'): el.tag.lower() for el in root.iter() if el.get('name') and not el.get('toName')}
    controls = {}
    for el in root.iter():
        if el.get('name') and el.get('toName'):
            kind = el.tag.lower()
            if kind == 'choices' and el.get('choice') == 'multiple':
                kind = 'choices-multiple'
            targets = {objects.get(t.strip()) for t in el.get('toName').split(',')}
            if kind == 'labels' and targets != {'text'}:  # offsets in characters only on Text; Audio has seconds
                kind = 'labels-' + '-'.join(sorted(str(t) for t in targets))
            controls[el.get('name')] = kind
    return controls


def _number(v, what):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise _Bad(f'{what} is not a finite number')
    return v


def _labels(value, key):
    labels = value.get(key)
    if not isinstance(labels, list) or not labels or not all(isinstance(x, str) for x in labels):
        raise _Bad(f'"{key}" is not a list of label names')
    return labels


def _value(item, kind):
    if item.get('type') != kind:
        raise _Bad(f'result type {item.get("type")!r} does not match the "{kind}" control')
    value = item.get('value')
    if not isinstance(value, dict):
        raise _Bad('"value" is not an object')
    return value


def _parse(kind, items):
    """One annotator's results for one control -> a label (choices; None = no answer) or a list
    of (label, geometry) regions."""
    if kind == 'choices':
        picked = []
        for item in items:
            choices = _value(item, kind).get('choices')
            if not isinstance(choices, list) or not all(isinstance(c, str) for c in choices):
                raise _Bad('"choices" is not a list of label names')
            picked += choices
        if len(picked) > 1:
            raise _Bad('more than one choice in a single-choice control')
        return picked[0] if picked else None
    regions = []
    for item in items:
        v = _value(item, kind)
        if kind == 'labels':
            start, end = _number(v.get('start'), '"start"'), _number(v.get('end'), '"end"')
            if end < start:
                raise _Bad('"end" is before "start"')
            regions += [(label, (start, end)) for label in _labels(v, kind)]
        else:
            x, y = _number(v.get('x'), '"x"'), _number(v.get('y'), '"y"')
            w, h = _number(v.get('width'), '"width"'), _number(v.get('height'), '"height"')
            if w < 0 or h < 0:
                raise _Bad('negative width or height')
            if _number(v.get('rotation', 0), '"rotation"'):
                raise _Unsupported('rotated rectangles are not supported')
            regions += [(label, (x, y, w, h)) for label in _labels(v, kind)]
    return regions


def compute(annotations, controls, iou_threshold=0.5):
    """`annotations`: iterable of (task_id, annotator, result list); a later entry for the same task
    and annotator replaces an earlier one. `controls`: {name: kind}, from controls_from_config.
    Returns one report per control. Results for names not in `controls` are ignored."""
    latest = {}
    for task_id, who, result in annotations:
        latest[task_id, who] = result

    reports = {name: {'control': name, 'type': kind, 'supported': kind in SUPPORTED, 'reason': None, 'metric': None,
                      'overall': {}, 'pairs': [], 'labels': [], 'skipped': []}
               for name, kind in sorted(controls.items())}  # fmt: skip
    values = {name: {} for name in reports}
    for (task_id, who), result in latest.items():
        items = defaultdict(list)
        for item in result if isinstance(result, list) else ():
            if isinstance(item, dict) and isinstance(item.get('from_name'), str) and item['from_name'] in reports:
                items[item['from_name']].append(item)
        for name, report in reports.items():
            if not report['supported']:
                continue
            try:
                if not isinstance(result, list):
                    raise _Bad('the result is not a list')
                value = _parse(report['type'], items[name])
            except _Bad as e:
                report['skipped'].append({'task': task_id, 'annotator': who, 'problem': str(e)})
                continue
            except _Unsupported as e:
                report.update(supported=False, reason=str(e))
                continue
            if value is not None:  # for spans and boxes [] counts: "nothing here", not "missing"
                values[name][task_id, who] = value

    for name, report in reports.items():
        if report['supported']:
            _control_report(report, values[name], iou_threshold)
        elif report['reason'] is None:
            kind = report['type']
            report['reason'] = ('multiple-choice controls are not supported (only single-choice)' if kind == 'choices-multiple'
                                else f'labels on {kind[7:]} are not supported (only on Text)' if kind.startswith('labels-')
                                else f'"{kind}" controls are not supported')  # fmt: skip
    return list(reports.values())


def _control_report(report, values, threshold):
    by_task = defaultdict(dict)
    for (task_id, who), value in values.items():
        by_task[task_id][who] = value
    annotators = sorted({who for (_, who) in values}, key=str)
    if report['type'] == 'choices':
        report['metric'] = 'kappa'
        return _choices_report(report, values, by_task, annotators)
    report['metric'] = 'f1'
    iou = span_iou if report['type'] == 'labels' else rect_iou
    return _regions_report(report, values, by_task, annotators, iou, threshold)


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
    """(task_id, annotator email, result) for the project's submitted, non-skipped annotations by
    annotators assigned to the task: the same work the progress page counts and its authors see."""
    from django.db.models import F
    from tasks.models import Annotation

    rows = Annotation.objects.filter(
        project=project, was_cancelled=False, task__annocrew_assignments__user_id=F('completed_by_id')
    )
    return rows.order_by('id').values_list('task_id', 'completed_by__email', 'result')


def project_report(project, iou_threshold=0.5):
    return compute(project_annotations(project), controls_from_config(project.label_config), iou_threshold)


CSV_HEADER = ['control', 'type', 'scope', 'annotator_a', 'annotator_b', 'label', 'n', 'metric', 'value', 'note']


def csv_rows(reports):
    for r in reports:
        base = [r['control'], r['type']]
        for x in r.get('skipped', []):
            yield base + ['skipped', x['annotator'], '', '', '', '', '', f'task {x["task"]}: {x["problem"]}']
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

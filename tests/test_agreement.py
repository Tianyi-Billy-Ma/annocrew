"""Agreement numbers checked against published worked examples and established libraries."""

import math
import random

import krippendorff
import pytest
from sklearn.metrics import cohen_kappa_score

from annocrew.agreement import (
    cohen_kappa,
    compute,
    f1,
    krippendorff_alpha_nominal,
    match_counts,
    percent_agreement,
    rect_iou,
    span_iou,
)


def test_kappa_worked_example():
    # Wikipedia "Cohen's kappa", worked example: 20 yes/yes, 5 yes/no, 10 no/yes, 15 no/no -> 0.4
    pairs = [('y', 'y')] * 20 + [('y', 'n')] * 5 + [('n', 'y')] * 10 + [('n', 'n')] * 15
    assert percent_agreement(pairs) == pytest.approx(0.7)
    assert cohen_kappa(pairs) == pytest.approx(0.4)


def test_kappa_matches_sklearn():
    rng = random.Random(0)
    for _ in range(50):
        a = [rng.choice('abc') for _ in range(30)]
        b = [x if rng.random() < 0.6 else rng.choice('abc') for x in a]
        assert cohen_kappa(list(zip(a, b))) == pytest.approx(cohen_kappa_score(a, b))


# Krippendorff (2011), "Computing Krippendorff's Alpha-Reliability", nominal example: alpha = 0.743
KRIPPENDORFF_2011 = [
    [1, 2, 3, 3, 2, 1, 4, 1, 2, None, None, None],
    [1, 2, 3, 3, 2, 2, 4, 1, 2, 5, None, 3],
    [None, 3, 3, 3, 2, 3, 4, 2, 2, 5, 1, None],
    [1, 2, 3, 3, 2, 4, 4, 1, 2, 5, 1, None],
]


def _units(coders):
    return [[c[i] for c in coders if c[i] is not None] for i in range(len(coders[0]))]


def test_alpha_worked_example():
    assert round(krippendorff_alpha_nominal(_units(KRIPPENDORFF_2011)), 3) == 0.743


def test_alpha_matches_library_with_missing_values():
    rng = random.Random(1)
    for _ in range(30):
        coders = [[rng.choice([1, 2, 3, None]) for _ in range(25)] for _ in range(4)]
        data = [[math.nan if v is None else v for v in c] for c in coders]
        expected = krippendorff.alpha(reliability_data=data, level_of_measurement='nominal')
        assert krippendorff_alpha_nominal(_units(coders)) == pytest.approx(expected)


def test_zero_variance_is_undefined_not_a_number():
    pairs = [('pos', 'pos')] * 5
    assert percent_agreement(pairs) == 1.0
    assert cohen_kappa(pairs) is None
    assert krippendorff_alpha_nominal([['pos', 'pos']] * 5) is None
    assert cohen_kappa([]) is None and percent_agreement([]) is None


def test_iou_and_matching():
    assert span_iou((0, 10), (5, 15)) == pytest.approx(5 / 15)
    assert rect_iou((0, 0, 10, 10), (5, 5, 10, 10)) == pytest.approx(25 / 175)
    a = [('PER', (0, 5)), ('ORG', (10, 20)), ('PER', (30, 35))]
    b = [('PER', (0, 5)), ('PER', (10, 20)), ('PER', (31, 35))]
    assert match_counts(a, b, span_iou, 0.5) == (2, 1, 1)  # label must match; (30,35)~(31,35) iou .8
    assert match_counts(a, b, span_iou, 0.9) == (1, 2, 2)
    assert f1(2, 1, 1) == pytest.approx(2 / 3) and f1(0, 0, 0) is None


def choice(label, name='sentiment'):
    return {'from_name': name, 'to_name': 'text', 'type': 'choices', 'value': {'choices': [label]}}


def span(label, start, end):
    return {'from_name': 'ner', 'to_name': 'text', 'type': 'labels',
            'value': {'start': start, 'end': end, 'labels': [label]}}  # fmt: skip


def rect(label, x, y, w, h, rotation=0):
    return {'from_name': 'box', 'to_name': 'img', 'type': 'rectanglelabels',
            'value': {'x': x, 'y': y, 'width': w, 'height': h, 'rotation': rotation, 'rectanglelabels': [label]}}  # fmt: skip


def by_control(reports):
    return {r['control']: r for r in reports}


def test_compute_choices_pairs_labels_and_missing():
    rows = []
    a = ['pos', 'neg', 'pos', 'pos', 'neg', None]
    b = ['pos', 'neg', 'neg', 'pos', None, 'neg']
    c = ['pos', None, 'neg', 'pos', 'neg', 'neg']
    for who, labels in (('a', a), ('b', b), ('c', c)):
        rows += [(t, who, [choice(v)]) for t, v in enumerate(labels) if v is not None]
    rows.append((0, 'a', [choice('neg')]))  # an earlier annotation by 'a' on task 0 is replaced...
    rows.append((0, 'a', [choice('pos')]))  # ...by the latest one
    r = by_control(compute(rows))['sentiment']
    assert r['supported'] and r['metric'] == 'kappa'
    ab = next(p for p in r['pairs'] if (p['a'], p['b']) == ('a', 'b'))
    assert ab['n'] == 4 and ab['percent'] == pytest.approx(3 / 4)
    assert ab['kappa'] == pytest.approx(cohen_kappa_score(['pos', 'neg', 'pos', 'pos'], ['pos', 'neg', 'neg', 'pos']))
    coders = [[v for v in x] for x in (a, b, c)]
    expected = krippendorff.alpha(
        reliability_data=[[{'pos': 1, 'neg': 2}.get(v, math.nan) for v in x] for x in coders],
        level_of_measurement='nominal',
    )
    assert r['overall']['alpha'] == pytest.approx(expected)
    assert {lab['label'] for lab in r['labels']} == {'pos', 'neg'}


def test_compute_one_annotator_and_unsupported():
    rows = [(1, 'a', [choice('pos'), {'from_name': 'note', 'type': 'textarea', 'value': {'text': ['x']}}])]
    rows.append((2, 'a', [choice('pos')]))
    reports = by_control(compute(rows))
    assert reports['sentiment']['supported'] and reports['sentiment']['overall'] == {}
    assert 'two annotators' in reports['sentiment']['reason']
    assert not reports['note']['supported'] and 'not supported' in reports['note']['reason']
    multi = [(1, 'a', [{'from_name': 's', 'type': 'choices', 'value': {'choices': ['x', 'y']}}]),
             (1, 'b', [choice('x', 's')])]  # fmt: skip
    assert not by_control(compute(multi))['s']['supported']


def test_compute_spans_and_rectangles():
    rows = [
        (1, 'a', [span('PER', 0, 5), span('ORG', 10, 20)]),
        (1, 'b', [span('PER', 0, 5), span('ORG', 12, 20)]),
        (2, 'a', [span('PER', 0, 4)]),
        (2, 'b', []),
        (1, 'a', [span('PER', 0, 5), span('ORG', 10, 20), rect('car', 0, 0, 10, 10)]),
    ]
    rows.append((1, 'b', [span('PER', 0, 5), span('ORG', 12, 20), rect('car', 1, 1, 10, 10)]))
    reports = by_control(compute(rows, iou_threshold=0.5))
    ner = reports['ner']
    # task 1: both match (ORG iou .8); task 2: a has one span, b none -> tp 2, fp 1, fn 0
    assert ner['overall']['f1'] == pytest.approx(f1(2, 1, 0))
    assert {lab['label']: lab['f1'] for lab in ner['labels']} == {'ORG': 1.0, 'PER': pytest.approx(f1(1, 1, 0))}
    assert reports['box']['overall']['f1'] == 1.0  # iou 81/119 = .68
    strict = by_control(compute(rows, iou_threshold=0.9))
    assert strict['ner']['overall']['f1'] == pytest.approx(f1(1, 2, 1))
    rotated = [(1, 'a', [rect('car', 0, 0, 5, 5, rotation=30)]), (1, 'b', [rect('car', 0, 0, 5, 5)])]
    assert not by_control(compute(rotated))['box']['supported']

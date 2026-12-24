"""The WP8 comparison requires every sample in every planned pair."""

import json

import pytest

from analyze import analyze, BASE, compare, order, VARIANT


@pytest.fixture
def trials(tmp_path):
    protocol = dict(pairs=2, samples=2, warmup=1, order=[order(1), order(2)])
    (tmp_path / 'protocol.json').write_text(json.dumps(protocol))
    for pair, implementations in enumerate(protocol['order'], 1):
        for slot, rmw in enumerate(implementations, 1):
            folder = tmp_path / f'{pair:02d}-{slot}-{rmw}'
            folder.mkdir()
            peer = dict(pair=pair, slot=slot, rmw=rmw, peer_exit=0, domain=pair)
            stats = dict(received=2, warmup=1)
            client = dict(rmw=rmw, domain=pair, fixed=stats, image=stats)
            (folder / 'peer.json').write_text(json.dumps(peer))
            (folder / 'client.json').write_text(json.dumps(client))
            delta = 10 if rmw == VARIANT else 0
            (folder / 'samples.csv').write_text(
                'topic,sequence,publish_ns,roundtrip_ns\n'
                f'fixed,2,10,{90 + delta}\nfixed,3,20,{110 + delta}\n'
                'image,2,20,500\nimage,3,10,200\n')
    return tmp_path


def test_balanced_pairs_and_sign_test(trials):
    assert order(1) == [BASE, VARIANT]
    assert order(2) == [VARIANT, BASE]
    analyze(trials)
    report = json.loads((trials / 'summary.json').read_text())['summary']
    fixed = report['fixed.roundtrip_ns.p50']
    assert fixed['change_pct'] == pytest.approx(10)
    assert fixed['differences_ns'] == [10, 10]
    assert fixed['worse_pairs'] == 2
    assert fixed['p_worse'] == 0.25
    assert report['image.publish_ns.mean']['p_worse'] == 1
    assert compare([2, 3, 4], [3, 3, 2])['p_worse'] == 0.75


@pytest.mark.parametrize('invalid', [
    'missing', 'duplicate', 'order', 'duration', 'domain', 'exit',
])
def test_incomplete_pairs_do_not_produce_summary(trials, invalid):
    folder = trials / f'02-2-{BASE}'
    samples = folder / 'samples.csv'
    rows = samples.read_text().splitlines()
    if invalid == 'missing':
        rows.pop()
    elif invalid == 'duplicate':
        rows.append(rows[-1])
    elif invalid == 'order':
        rows[-1], rows[-2] = rows[-2], rows[-1]
    elif invalid == 'duration':
        rows[1] = 'fixed,2,70,50'
    else:
        peer = folder / 'peer.json'
        meta = json.loads(peer.read_text())
        meta['domain' if invalid == 'domain' else 'peer_exit'] = 9
        peer.write_text(json.dumps(meta))
    samples.write_text('\n'.join(rows) + '\n')
    with pytest.raises(ValueError):
        analyze(trials)
    assert not (trials / 'summary.json').exists()

"""Serialize final node destruction in one private fan-out trial."""
import fcntl
import json
from pathlib import Path
from time import monotonic_ns


def guarded(base, config, index):
    """Lock only the local trial file after work has stopped, and record each interval."""
    class TrialNode(base):
        def destroy_node(self):
            path = Path(config)
            requested = monotonic_ns()
            with path.open('rb') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                begin = monotonic_ns()
                result = super().destroy_node()
                end = monotonic_ns()
            with (path.parent / f'close-{index}.json').open('x') as out:
                json.dump(dict(index=index, requested=requested, begin=begin, end=end), out)
            return result

    return TrialNode


def verify(path, peers):
    """Only accept a complete, non-overlapping set of final node closes after the last read."""
    events = []
    for i, peer in enumerate(peers):
        event = json.loads((path / f'close-{i}.json').read_text())
        if event['index'] != i or not 0 < event['requested'] <= event['begin'] <= event['end']:
            raise ValueError('invalid close record')
        events.append(event)
    last = max(r[-1] for peer in peers for r in peer['records'])
    if any(row['requested'] < last for row in events):
        raise ValueError('close before the last measurement')
    events.sort(key=lambda e: e['begin'])
    if any(a['end'] > b['begin'] for a, b in zip(events, events[1:])):
        raise ValueError('overlapping node destruction')
    return events

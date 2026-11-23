"""Run the unchanged CPU peer after checking its actual M18 Python import."""

import argparse
import json
from pathlib import Path
import sys

from experiments.g5.cpu_latency.provenance import digest
from .provenance import BUILD, INSTALL, PACKAGE, save


def main():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument('--arm', choices=('before', 'after'), required=True)
    args, rest = parser.parse_known_args()
    output = Path(rest[rest.index('--output') + 1])
    from rclpy_hermos import _native
    from rclpy_hermos.subscription import waitable
    from rclpy_hermos.subscription.typed import SubscriptionWaitable
    expected = INSTALL / args.arm / PACKAGE / 'subscription/waitable.py'
    actual = Path(waitable.__file__).resolve()
    inputs = json.loads((BUILD / 'inputs.json').read_text())
    expected_hash = inputs['arm_files'][args.arm][str(PACKAGE / 'subscription/waitable.py')]
    if actual != expected or digest(actual) != expected_hash:
        raise RuntimeError('wrong M18 waitable imported')
    if SubscriptionWaitable is not waitable.SubscriptionWaitable:
        raise RuntimeError('typed subscription uses another waitable')
    if not Path(_native.__file__).resolve().is_relative_to(INSTALL / args.arm):
        raise RuntimeError('wrong native prefix imported')
    identity = dict(arm=args.arm, waitable_path=str(actual), waitable_sha256=expected_hash,
                    native_path=str(Path(_native.__file__).resolve()),
                    native_sha256=digest(Path(_native.__file__)))
    save(output.with_suffix('.identity.json'), identity)
    sys.argv = [sys.argv[0], *rest]
    from experiments.g5.cpu_latency.peer import main as run
    run()
    if digest(actual) != expected_hash:
        raise RuntimeError('waitable changed while peer ran')


if __name__ == '__main__':
    main()

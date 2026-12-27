"""Validate the baseline's whole-payload checksum and bounded sequence contract."""

import pytest

from experiments.g5.gpu_fanout.vanilla_peer import validate_checksum


def test_full_payload_and_header_are_both_accounted():
    validate_checksum(257, (1024-8)*(257 % 251)+2, size=1024, total=400, message_sequence=257)


@pytest.mark.parametrize('sequence,actual,message_sequence', [
    (-1, 0, -1), (400, 0, 400), (2, 0, 2), (2, (1024-8)*2+2, 3),
])
def test_corruption_or_wrong_sequence_is_a_protocol_error(sequence, actual, message_sequence):
    with pytest.raises(RuntimeError, match='sequence|checksum'):
        validate_checksum(sequence, actual, size=1024, total=400, message_sequence=message_sequence)


def test_reusable_staging_writes_directly_into_the_same_message_array():
    from types import SimpleNamespace
    from experiments.g5.gpu_fanout.vanilla_peer import reusable_staging

    torch = pytest.importorskip('torch')
    message, view = reusable_staging(SimpleNamespace, torch, 32)
    assert view.dtype == torch.uint8 and view.device.type == 'cpu'
    assert view.data_ptr() == message.data.buffer_info()[0]
    first = message.data
    for seq in (4, 257):
        source = torch.full((32,), seq % 251, dtype=torch.uint8)
        source[:8].view(torch.int64).fill_(seq)
        view.copy_(source, non_blocking=False)
        assert message.data is first
        assert bytes(message.data) == seq.to_bytes(8, 'little') + bytes([seq % 251]) * 24

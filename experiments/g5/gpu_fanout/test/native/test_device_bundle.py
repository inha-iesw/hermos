"""Fail before module loading if the device bundle targets an unexpected host."""

import pytest

from experiments.g5.gpu_fanout.native.bundle import validate_module


def metadata():
    return dict(name='hermos_rclpy', devmode='0660', vermagic='6.8.1-tegra SMP',
                srcversion='84EF89C0', kernel='6.8.1-tegra', architecture='aarch64')


def test_matching_kernel_and_group_only_device_are_accepted():
    validate_module(metadata())


@pytest.mark.parametrize('key,value', [
    ('kernel', '6.8.1'), ('name', 'hermos'), ('devmode', '0666'), ('vermagic', ''),
    ('srcversion', ''), ('architecture', 'x86_64'),
])
def test_wrong_module_identity_stops_before_packaging(key, value):
    with pytest.raises(ValueError):
        validate_module(metadata() | {key: value})

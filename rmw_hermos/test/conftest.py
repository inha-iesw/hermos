"""Keep discovery, logs and middleware selection local to each test."""

import os

from domain_coordinator import domain_id
import pytest


@pytest.fixture
def ros_env(tmp_path, monkeypatch):
    for key in ('LD_PRELOAD', 'FASTRTPS_DEFAULT_PROFILES_FILE', 'FASTDDS_DEFAULT_PROFILES_FILE',
                'ROS_DISCOVERY_SERVER', 'RMW_FASTRTPS_USE_QOS_FROM_XML'):
        monkeypatch.delenv(key, raising=False)
    with domain_id() as domain:
        monkeypatch.setenv('ROS_DOMAIN_ID', str(domain))
        monkeypatch.setenv('ROS_LOCALHOST_ONLY', '1')
        monkeypatch.setenv('ROS_LOG_DIR', str(tmp_path))
        monkeypatch.setenv('SKIP_DEFAULT_XML', '1')
        yield dict(os.environ, RMW_IMPLEMENTATION='rmw_hermos')

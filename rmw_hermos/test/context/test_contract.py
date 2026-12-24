"""Run identical RMW-level checks without the ROS middleware selector."""

import os
import subprocess
from xml.etree import ElementTree

from domain_coordinator import domain_id
import pytest


@pytest.mark.parametrize('implementation', ['rmw_fastrtps_cpp', 'rmw_hermos'])
def test_direct_contract(ros_env, tmp_path, implementation):
    ros_env.pop('GTEST_FILTER', None)
    ros_env['RMW_IMPLEMENTATION'] = implementation
    executable = os.environ[implementation.upper() + '_CONTRACT']
    report = tmp_path / 'contract.xml'
    with domain_id() as other_domain:
        ros_env['OTHER_DOMAIN'] = str(other_domain)
        result = subprocess.run([executable, f'--gtest_output=xml:{report}'], env=ros_env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, timeout=30)
    assert result.returncode == 0, result.stdout
    report = ElementTree.parse(report)
    assert report.findall(".//testcase[@status='run'][@result='completed']"), result.stdout

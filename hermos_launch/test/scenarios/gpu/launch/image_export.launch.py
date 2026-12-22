"""Run the device acceptance image writer and registered GPU export peer."""

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration

from hermos_launch.actions import HermosPeerGroup
from hermos_launch.description import HermosPeer


def pipeline(context):
    directory = LaunchConfiguration('output_directory').perform(context)
    encoding = LaunchConfiguration('encoding').perform(context)
    observe_exit = LaunchConfiguration('observe_exit').perform(context) == 'true'
    pool = dict(block_bytes=64, max_reads=4, max_message_bytes=64)
    writer = HermosPeer(peer_id='writer', role='gpu',
        factory='hermos_gpu_examples.pipeline.image:writer',
        arguments=[directory, LaunchConfiguration('writer_encoding').perform(context)], pool=dict(blocks=8, **pool))
    exporter = HermosPeer(peer_id='exporter', role='gpu', on_exit='keep',
        factory=('hermos_gpu_examples.pipeline.image:controlled_exporter' if observe_exit
                 else 'rclpy_hermos_gpu.dds_export.image:create'),
        arguments=([directory] if observe_exit else []) + [
                   '--input', '/camera/tensor', '--output', '/debug/camera/image',
                   '--width', '3', '--height', '2', '--encoding', encoding,
                   '--frame-id', 'camera_optical', '--rate-hz', LaunchConfiguration('rate_hz'),
                   '--queue-depth', LaunchConfiguration('queue_depth')],
        pool=dict(blocks=0, **pool))
    peers = [writer, exporter]
    if observe_exit:
        peers.append(HermosPeer(peer_id='reader', role='gpu',
            factory='hermos_gpu_examples.pipeline.image:reader',
            arguments=[directory], pool=dict(blocks=0, **pool)))
    return [HermosPeerGroup(peers=peers, log_directory=directory,
                            startup_timeout=60, stop_timeout=5, max_restarts=0)]


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('output_directory'),
        DeclareLaunchArgument('encoding', default_value='rgb8', choices=['mono8', 'rgb8']),
        DeclareLaunchArgument('writer_encoding', default_value=LaunchConfiguration('encoding')),
        DeclareLaunchArgument('rate_hz', default_value='30'),
        DeclareLaunchArgument('queue_depth', default_value='4'),
        DeclareLaunchArgument('observe_exit', default_value='false', choices=['true', 'false']),
        OpaqueFunction(function=pipeline),
    ])

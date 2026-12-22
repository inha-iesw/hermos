"""Read the same small descriptor under its original immutable CPU owner."""


def checked_reader(report, warmup):
    """Check every warm-up descriptor against the Python result before mapping."""
    from rclpy_hermos_gpu.descriptor_reader import read
    from rclpy_hermos_gpu.endpoint.metadata import read_descriptor

    report['descriptor_reads'] = report['compared_descriptors'] = 0

    def checked(message):
        metadata = read(message._owner)
        report['descriptor_reads'] += 1
        if report['compared_descriptors'] < warmup:
            if metadata != read_descriptor(message):
                raise ValueError('native and Python descriptors differ')
            report['compared_descriptors'] += 1
        return metadata

    return checked

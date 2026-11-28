"""A copy kept on purpose (old API kept for one release); the finding id is listed in `ignore`."""


def can_archive(project):
    return project.closed and not project.pinned


def legacy_can_archive(project):
    return project.closed and not project.pinned

from collections.abc import Callable


def stage_package(
    package_path: str,
    staging_dir: str,
    on_progress: Callable[[int], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> None:
    raise NotImplementedError("TODO (PDC9-05): implementasi stage_package")

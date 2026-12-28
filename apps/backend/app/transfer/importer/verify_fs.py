from collections.abc import Callable


def verify_package(
    staging_dir: str,
    workers: int = 4,
    on_progress: Callable[[int], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> list[str]:
    raise NotImplementedError("TODO (PDC9-03): implementasi verify_package")

from typing import Any


class ImportPackageError(Exception):
    code = "IMPORT_FAILED"

    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.details = details or {}


class PackageInvalidError(ImportPackageError):
    code = "PACKAGE_INVALID"


class PackageCorruptError(ImportPackageError):
    code = "PACKAGE_CORRUPT"

    def __init__(self, bad_files: list[str]) -> None:
        super().__init__("Checksum tidak cocok.", {"bad_files": list(bad_files)})


class DiskFullError(ImportPackageError):
    code = "DISK_FULL"

    def __init__(self, needed_bytes: int) -> None:
        super().__init__("Ruang disk tidak cukup.", {"needed_bytes": needed_bytes})


class SchemaTooNewError(ImportPackageError):
    code = "SCHEMA_TOO_NEW"


class BackupFailedError(ImportPackageError):
    code = "BACKUP_FAILED"


class SwapFailedError(ImportPackageError):
    code = "SWAP_FAILED"


def to_error_payload(error: Exception) -> dict[str, Any]:
    return {
        "code": getattr(error, "code", "IMPORT_FAILED"),
        "message": str(error),
        "details": getattr(error, "details", {}),
    }


def validate_manifest_path(raw_path: str) -> str:
    if not isinstance(raw_path, str) or not raw_path:
        raise PackageInvalidError("Path manifest tidak valid atau kosong.")
    if "\\" in raw_path or raw_path.startswith("/"):
        raise PackageInvalidError(f"Path manifest tidak valid: {raw_path}")
    parts = raw_path.split("/")
    if ".." in parts or ":" in parts[0]:
        raise PackageInvalidError(f"Path traversal terdeteksi: {raw_path}")
    return raw_path


def validate_manifest(manifest: Any) -> dict[str, str]:
    if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), list):
        raise PackageInvalidError("Struktur manifest.json harus berupa {'files': [...]}.")

    expected: dict[str, str] = {}
    for entry in manifest["files"]:
        if not isinstance(entry, dict):
            raise PackageInvalidError("Setiap entri manifest harus berupa object.")
        path = validate_manifest_path(entry.get("path", ""))
        sha256 = entry.get("sha256")
        if not isinstance(sha256, str) or not sha256:
            raise PackageInvalidError(f"Hash sha256 tidak valid untuk: {path}")
        if path in expected:
            raise PackageInvalidError(f"Path duplikat di manifest: {path}")
        expected[path] = sha256.lower()
    return expected

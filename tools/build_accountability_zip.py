"""Build the standalone accountability-service.zip artifact."""
from __future__ import annotations

import os
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SERVICE_SOURCE = REPOSITORY_ROOT / "accountability_service"
OUTPUT_ZIP = REPOSITORY_ROOT / "accountability-service.zip"
ARCHIVE_ROOT = PurePosixPath("accountability_service")


def build_accountability_zip() -> None:
    if not SERVICE_SOURCE.is_dir():
        raise FileNotFoundError(f"Accountability service folder is missing: {SERVICE_SOURCE}")

    with tempfile.NamedTemporaryFile(
        prefix=".accountability-",
        suffix=".tmp",
        dir=REPOSITORY_ROOT,
        delete=False,
    ) as temporary_file:
        temporary_zip = Path(temporary_file.name)

    try:
        with zipfile.ZipFile(temporary_zip, "w", zipfile.ZIP_DEFLATED) as archive:
            for source in sorted(SERVICE_SOURCE.rglob("*")):
                if not source.is_file():
                    continue
                relative_parts = source.relative_to(SERVICE_SOURCE).parts
                if (
                    "__pycache__" in relative_parts
                    or "data" in relative_parts
                    or source.suffix in {".pyc", ".db", ".sqlite", ".sqlite3"}
                    or source.name == ".env"
                ):
                    continue
                relative = PurePosixPath(*source.relative_to(SERVICE_SOURCE).parts)
                archive.write(source, (ARCHIVE_ROOT / relative).as_posix())
            archive.write(
                REPOSITORY_ROOT / "requirements-accountability.txt",
                "requirements-accountability.txt",
            )

        os.replace(temporary_zip, OUTPUT_ZIP)
    finally:
        if temporary_zip.exists():
            temporary_zip.unlink()

    print(f"Created {OUTPUT_ZIP} ({OUTPUT_ZIP.stat().st_size:,} bytes)")


if __name__ == "__main__":
    build_accountability_zip()

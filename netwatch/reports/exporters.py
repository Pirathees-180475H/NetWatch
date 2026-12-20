"""Chooses the right export for a file name."""
import os
from pathlib import Path

from netwatch.reports.builder import Report


def export(data, report: Report, path: Path) -> None:
    """Write next to the target first, so a failure never leaves half a file."""
    # Imported here because these libraries are large and rarely needed.
    kind = path.suffix.lower()
    if kind == ".csv":
        from netwatch.reports.export_csv import export as write
    elif kind == ".xlsx":
        from netwatch.reports.export_excel import export as write
    else:
        from netwatch.reports.export_pdf import export as write
    draft = path.with_name(path.name + ".part")
    try:
        with data.reading() as conn:
            write(conn, report, draft)
        os.replace(draft, path)
    finally:
        draft.unlink(missing_ok=True)

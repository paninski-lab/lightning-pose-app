"""RPC endpoint that sorts a label file's rows by video (session), then frame.

Only the order of the data rows changes: the three header rows and every
row's text (numbers as stored, empty cells, line endings) are written back
byte for byte. In a multiview project every view's file gets the same order,
because LP pairs row *i* across the view files
(``MultiviewHeatmapDataset.check_data_images_names`` in
``lightning_pose/data/datasets.py``).
"""

from __future__ import annotations

import re
import shutil
import time
from pathlib import Path

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from litpose_app import deps
from litpose_app.deps import ProjectInfoGetter
from litpose_app.project_cache import drop_file_check, relative_data_path
from litpose_app.routes.rename_project_files import _read_exact, _split_first_field
from litpose_app.routes.validate_files import _label_header_messages, _under
from litpose_app.session_view import split_session_view
from litpose_app.utils.file_transaction import replace_files
from litpose_app.utils.fix_empty_first_row import fix_empty_first_row
from litpose_app.utils.mv_label_file import label_files_lock

router = APIRouter()

HEADER_ROWS = 3


class SortLabelFileRequest(BaseModel):
    """Sort the label file that holds ``path`` (one view's CSV in a multiview project)."""

    projectKey: str
    path: str


class SortLabelFileResponse(BaseModel):
    """``changed`` is False when the rows were already in order and nothing was written."""

    changed: bool
    paths: list[str]
    message: str


@router.post("/app/v0/rpc/sortLabelFile")
def sort_label_file(
    request: SortLabelFileRequest,
    project_info_getter: ProjectInfoGetter = Depends(deps.project_info_getter),
) -> SortLabelFileResponse:
    """Sort the rows of a label file (every view's file) by video, then frame number.

    Refuses when the view files don't hold the same frames, when a row can't be
    read back as one line, or when a ``bboxes`` file is paired with the label
    file (LP requires its rows in the label file's order). The previous file
    is kept next to it as ``<name>.bak``.
    """
    project = project_info_getter(request.projectKey)
    data_dir = project.paths.data_dir
    path = Path(request.path).resolve()
    model_dir = project.paths.model_dir
    if (
        path.suffix.lower() != ".csv"
        or not path.is_file()
        or not _under(path, data_dir)
        or (model_dir is not None and _under(path, model_dir))
    ):
        raise HTTPException(
            status_code=400, detail="Choose a label CSV in the data directory."
        )

    files = _view_files(path, project.config.view_names)
    with label_files_lock:
        tables = {view: _read_rows(csv, view) for view, csv in files}
        _check_same_frames(tables)
        _check_no_bbox_file([csv for _, csv in files])
        orders = {view: _sorted_order(table) for view, table in tables.items()}
        paths = [str(csv) for _, csv in files]
        if all(order == list(range(len(order))) for order in orders.values()):
            return SortLabelFileResponse(
                changed=False, paths=paths, message="Already sorted; nothing was changed."
            )
        _write_sorted(tables, orders)

    for _, csv in files:
        rel = relative_data_path(data_dir, csv)
        if rel is not None:
            drop_file_check(data_dir, "labels", rel)
    return SortLabelFileResponse(
        changed=True,
        paths=paths,
        message="Sorted by video, then frame. The previous order is saved as .bak.",
    )


def _view_files(path: Path, view_names: list[str]) -> list[tuple[str | None, Path]]:
    """Every view's CSV of the label file holding ``path``, as ``(view, path)``."""
    parts = split_session_view(path.stem, view_names)
    if parts is None:
        return [(None, path)]
    session = parts[0]
    files = [(view, path.with_name(f"{session}_{view}{path.suffix}")) for view in view_names]
    missing = [csv.name for _, csv in files if not csv.is_file()]
    if missing:
        raise HTTPException(
            status_code=400,
            detail="Every view needs its label file; missing: " + ", ".join(missing),
        )
    return files


class _Table(BaseModel):
    """One CSV split into its header text and one text line per data row."""

    path: Path
    header: str
    rows: list[str]
    keys: list[str]
    last_newline: bool


def _read_rows(csv: Path, view: str | None) -> _Table:
    """Split ``csv`` into header and row lines, checked against how pandas reads it.

    Refuses a file that isn't a label CSV (three header rows with x and y), such
    as a bbox file, whose rows pandas would otherwise read as header rows.
    """
    try:
        text = _read_exact(csv)
    except UnicodeDecodeError as err:
        raise HTTPException(
            status_code=400,
            detail=f"{csv.name} can't be read as a label file: it is not UTF-8 text.",
        ) from err
    issue, _warning = _label_header_messages(csv)
    if issue:
        raise HTTPException(status_code=400, detail=f"{csv.name}: {issue}")
    lines = text.splitlines(keepends=True)
    header, rows = lines[:HEADER_ROWS], lines[HEADER_ROWS:]
    last_newline = not rows or rows[-1].endswith(("\n", "\r"))
    if rows and not last_newline:
        rows[-1] += _newline((header + rows)[-2] if len(header + rows) > 1 else "\n")
    index = [_index_path(row) for row in rows]
    try:
        df = fix_empty_first_row(pd.read_csv(csv, header=[0, 1, 2], index_col=0))
    except Exception as err:
        raise HTTPException(
            status_code=400, detail=f"{csv.name} can't be read as a label file: {err}"
        ) from err
    if [str(i).replace("\\", "/") for i in df.index] != index:
        raise HTTPException(
            status_code=400,
            detail=f"{csv.name} has blank lines or rows that span lines; it was not sorted.",
        )
    return _Table(
        path=csv,
        header="".join(header),
        rows=rows,
        keys=[_frame_key(i, view) for i in index],
        last_newline=last_newline,
    )


def _newline(line: str) -> str:
    if line.endswith("\r\n"):
        return "\r\n"
    if line.endswith("\r"):
        return "\r"
    return "\n"


def _index_path(row: str) -> str:
    field, _ = _split_first_field(row.rstrip("\r\n"))
    if len(field) >= 2 and field.startswith('"') and field.endswith('"'):
        field = field[1:-1].replace('""', '"')
    return field.replace("\\", "/")


def _frame_key(index_path: str, view: str | None) -> str:
    """The frame path with its ``<session>_<view>`` folder read as ``<session>``."""
    parts = index_path.split("/")
    if view is not None and len(parts) >= 2:
        split = split_session_view(parts[-2], [view])
        if split is not None:
            parts[-2] = split[0]
    return "/".join(parts)


def _natural(text: str) -> tuple:
    """Digit runs compare as numbers, so img9 sorts before img10."""
    return tuple(
        int(chunk) if i % 2 else chunk.casefold()
        for i, chunk in enumerate(re.split(r"(\d+)", text))
    )


def _sort_key(key: str) -> tuple:
    folder, _, name = key.rpartition("/")
    return (_natural(folder), _natural(name), key)


def _sorted_order(table: _Table) -> list[int]:
    return sorted(range(len(table.keys)), key=lambda i: _sort_key(table.keys[i]))


def _check_same_frames(tables: dict[str | None, _Table]) -> None:
    """Refuse when the view files' frame keys don't match one to one.

    The key is the frame path with the view taken out of its ``<session>_<view>`` folder, so a
    layout that pairs views some other way (LP pairs them by image name) is refused too, and the
    message says what didn't match rather than claiming the frames differ.
    """
    first_view, first = next(iter(tables.items()))
    expected = sorted(first.keys)
    for view, table in tables.items():
        if sorted(table.keys) != expected:
            extra = sorted(set(table.keys) ^ set(first.keys))[:3]
            raise HTTPException(
                status_code=400,
                detail=(
                    f"The frame paths in the {first_view} and {view} files don't match once the "
                    "view is taken out of each <session>_<view> folder"
                    + (f" (for example {', '.join(extra)})" if extra else "")
                    + ", so they were not sorted. Sorting needs that folder layout "
                    "to pair each view's rows."
                ),
            )


def _check_no_bbox_file(csvs: list[Path]) -> None:
    """Refuse when a bboxes file is paired with the label file.

    LP requires a bbox file's rows in the label file's order
    (``HeatmapDataset.__init__`` in ``lightning_pose/data/datasets.py``).
    """
    for csv in csvs:
        if not csv.name.startswith("CollectedData"):
            continue
        bbox = csv.with_name("bboxes" + csv.name.removeprefix("CollectedData"))
        if bbox.exists():
            raise HTTPException(
                status_code=400,
                detail=(
                    f"{bbox.name} lists boxes in the order of {csv.name}; "
                    "sorting would break that, so nothing was sorted."
                ),
            )


def _write_sorted(
    tables: dict[str | None, _Table], orders: dict[str | None, list[int]]
) -> None:
    """Write each file's rows in their new order, keeping a one-step ``.bak``."""
    stamp = time.time_ns()
    staged: list[tuple[Path, Path]] = []
    try:
        for view, table in tables.items():
            rows = [table.rows[i] for i in orders[view]]
            if not table.last_newline:
                rows[-1] = rows[-1].rstrip("\r\n")
            tmp = table.path.with_name(f"{table.path.name}.{stamp}.tmp")
            with tmp.open("w", encoding="utf-8", newline="") as handle:
                handle.write(table.header + "".join(rows))
            staged.append((tmp, table.path))
        for _, target in staged:
            shutil.copy2(target, target.with_name(target.name + ".bak"))
    except BaseException:
        for tmp, _ in staged:
            tmp.unlink(missing_ok=True)
        raise
    replace_files(staged)

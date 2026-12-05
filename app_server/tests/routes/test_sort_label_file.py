"""Sort a label file's rows by video and frame, keeping every byte of each row."""

from pathlib import Path

from fastapi.testclient import TestClient

_HEADER = "scorer,s,s\nbodyparts,nose,nose\ncoords,x,y\n"


def _sort(client: TestClient, path: Path):
    return client.post(
        "/app/v0/rpc/sortLabelFile",
        json={"projectKey": "demo", "path": str(path)},
    )


def test_sorts_rows_by_video_then_frame_number_keeping_text(
    client: TestClient, register_project
):
    """img9 comes before img10, sessions are grouped, and header and numbers stay as stored.

    The first row is all empty, which pandas would otherwise read as the index name.
    """
    data_dir = register_project("demo", views=[], keypoints=["nose"])
    csv_path = data_dir / "CollectedData.csv"
    csv_path.write_text(
        _HEADER
        + "labeled-data/b/img10.png,,\n"
        + "labeled-data/a/img10.png,1.50,2.0000001\n"
        + "labeled-data/b/img9.png,3e2,4\n"
        + "labeled-data/a/img9.png,5,6\n"
    )

    response = _sort(client, csv_path)

    assert response.status_code == 200, response.text
    assert response.json()["changed"] is True
    assert csv_path.read_text() == (
        _HEADER
        + "labeled-data/a/img9.png,5,6\n"
        + "labeled-data/a/img10.png,1.50,2.0000001\n"
        + "labeled-data/b/img9.png,3e2,4\n"
        + "labeled-data/b/img10.png,,\n"
    )


def test_multiview_sorts_every_view_by_session_not_folder_name(
    client: TestClient, register_project
):
    """Both views get the same order, keyed by session: x before x2, though x_top sorts after x2_top."""
    data_dir = register_project("demo", views=["top", "bot"], keypoints=["nose"])
    for view in ("top", "bot"):
        (data_dir / f"CollectedData_{view}.csv").write_text(
            _HEADER
            + f"labeled-data/x2_{view}/img1.png,1,1\n"
            + f"labeled-data/x_{view}/img1.png,2,2\n"
        )

    response = _sort(client, data_dir / "CollectedData_bot.csv")

    assert response.status_code == 200, response.text
    for view in ("top", "bot"):
        assert (data_dir / f"CollectedData_{view}.csv").read_text() == (
            _HEADER
            + f"labeled-data/x_{view}/img1.png,2,2\n"
            + f"labeled-data/x2_{view}/img1.png,1,1\n"
        )


def test_multiview_refuses_when_views_hold_different_frames(
    client: TestClient, register_project
):
    data_dir = register_project("demo", views=["top", "bot"], keypoints=["nose"])
    top = data_dir / "CollectedData_top.csv"
    bot = data_dir / "CollectedData_bot.csv"
    top.write_text(_HEADER + "labeled-data/s_top/img2.png,1,1\nlabeled-data/s_top/img1.png,1,1\n")
    bot.write_text(_HEADER + "labeled-data/s_bot/img2.png,1,1\nlabeled-data/s_bot/img3.png,1,1\n")
    before = (top.read_text(), bot.read_text())

    response = _sort(client, top)

    assert response.status_code == 400
    assert "don't match" in response.json()["detail"]
    assert (top.read_text(), bot.read_text()) == before


def test_already_sorted_file_is_not_rewritten(client: TestClient, register_project):
    data_dir = register_project("demo", views=[], keypoints=["nose"])
    csv_path = data_dir / "CollectedData.csv"
    csv_path.write_text(_HEADER + "labeled-data/a/img9.png,1,1\nlabeled-data/a/img10.png,2,2")
    mtime = csv_path.stat().st_mtime_ns

    response = _sort(client, csv_path)

    assert response.status_code == 200, response.text
    assert response.json()["changed"] is False
    assert csv_path.stat().st_mtime_ns == mtime
    assert not csv_path.with_name("CollectedData.csv.bak").exists()


def test_keeps_previous_order_as_bak_and_last_row_without_newline(
    client: TestClient, register_project
):
    data_dir = register_project("demo", views=[], keypoints=["nose"])
    csv_path = data_dir / "CollectedData.csv"
    original = _HEADER + "labeled-data/a/img2.png,2,2\r\nlabeled-data/a/img1.png,1,1"
    csv_path.write_bytes(original.encode())

    assert _sort(client, csv_path).status_code == 200

    assert csv_path.read_bytes() == (
        _HEADER + "labeled-data/a/img1.png,1,1\r\nlabeled-data/a/img2.png,2,2"
    ).encode()
    assert csv_path.with_name("CollectedData.csv.bak").read_bytes() == original.encode()


def test_refuses_when_a_bboxes_file_is_paired(client: TestClient, register_project):
    """LP reads bboxes_<x>.csv in the label file's row order, so sorting would break it."""
    data_dir = register_project("demo", views=[], keypoints=["nose"])
    csv_path = data_dir / "CollectedData.csv"
    original = _HEADER + "labeled-data/a/img2.png,2,2\nlabeled-data/a/img1.png,1,1\n"
    csv_path.write_text(original)
    (data_dir / "bboxes.csv").write_text("x\n")

    response = _sort(client, csv_path)

    assert response.status_code == 400
    assert "bboxes.csv" in response.json()["detail"]
    assert csv_path.read_text() == original


def test_refuses_a_csv_that_is_not_a_label_file(client: TestClient, register_project):
    """A one-header CSV such as a bbox file would read as data rows; it is refused untouched."""
    data_dir = register_project("demo", views=[], keypoints=["nose"])
    bbox = data_dir / "bbox.csv"
    original = b",x,y,h,w\na/img2.png,1,1,1,1\na/img1.png,2,2,2,2\nb/img3.png,3,3,3,3\na/img0.png,4,4,4,4\n"
    bbox.write_bytes(original)

    response = _sort(client, bbox)

    assert response.status_code == 400
    assert "Not a label CSV" in response.json()["detail"]
    assert bbox.read_bytes() == original


def test_refuses_a_file_that_is_not_utf8(client: TestClient, register_project):
    data_dir = register_project("demo", views=[], keypoints=["nose"])
    csv_path = data_dir / "CollectedData.csv"
    original = (_HEADER + "labeled-data/caf\xe9/img2.png,2,2\nlabeled-data/a/img1.png,1,1\n").encode(
        "latin-1"
    )
    csv_path.write_bytes(original)

    response = _sort(client, csv_path)

    assert response.status_code == 400
    assert "can't be read as a label file" in response.json()["detail"]
    assert csv_path.read_bytes() == original

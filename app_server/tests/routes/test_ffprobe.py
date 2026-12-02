import json
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient


def test_run_ffprobe_unit():
    from litpose_app.routes.ffprobe import run_ffprobe

    with patch("subprocess.run") as mock_run:
        mock_proc = MagicMock()
        mock_proc.returncode = 0

        # Mock metadata
        metadata = {
            "format": {
                "duration": "10.0",
                "size": "1000",
                "bit_rate": "1000000",
                "format_name": "mp4",
            },
            "streams": [
                {
                    "codec_name": "h264",
                    "width": 1280,
                    "height": 720,
                    "avg_frame_rate": "30/1",
                    "r_frame_rate": "30/1",
                }
            ],
            "frames": [{"pict_type": "I"}, {"pict_type": "I"}, {"pict_type": "P"}],
        }
        mock_proc.stdout = json.dumps(metadata)
        mock_run.return_value = mock_proc

        result = run_ffprobe("dummy.mp4")
        assert result["is_all_intra"] is False
        assert result["duration"] == 10.0

        # Verify ffprobe command
        args, kwargs = mock_run.call_args
        command = args[0]
        assert "-read_intervals" in command
        assert "%+10" in command
        assert "frame=pict_type" in command[command.index("-show_entries") + 1]

        # Test case: All intra
        metadata["frames"] = [{"pict_type": "I"}] * 5
        mock_proc.stdout = json.dumps(metadata)
        result = run_ffprobe("dummy.mp4")
        assert result["is_all_intra"] is True

        # Test case: Respects max_frames heuristic (first 60 are I, 61st is P)
        metadata["frames"] = [{"pict_type": "I"}] * 60 + [{"pict_type": "P"}]
        mock_proc.stdout = json.dumps(metadata)
        result = run_ffprobe("dummy.mp4")
        assert result["is_all_intra"] is True

def test_ffprobe_endpoint(client: TestClient, register_project, tmp_path):
    project_key = "test_proj"
    register_project(project_key)

    # Create a dummy mp4 file
    video_path = tmp_path / "test_video.mp4"
    video_path.write_text("dummy video content")

    with patch("litpose_app.routes.ffprobe.run_ffprobe") as mock_run:
        mock_run.return_value = {
            "file_path": str(video_path),
            "duration": 10.0,
            "width": 1280,
            "height": 720,
            "fps": 30,
            "format": "mov,mp4",
            "size": 1000,
            "codec": "h264",
            "is_vfr": False,
            "bitrate_str": "1.0 Mbps",
            "dar": "16:9",
            "sar": "1:1",
            "color_space": "bt709",
            "is_all_intra": True,
        }

        response = client.post(
            "/app/v0/rpc/ffprobe",
            json={
                "projectKey": project_key,
                "path": str(video_path),
            }
        )

        assert response.status_code == 200
        data = response.json()
        assert data["is_all_intra"] is True
        assert data["width"] == 1280

def test_cached_all_intra_is_dropped_when_the_video_changes(
    client: TestClient, register_project
):
    """A replaced mp4 is probed again. The previous all-intra result is not reused."""
    data_dir = register_project("demo")
    video = data_dir / "videos" / "clip.mp4"
    video.parent.mkdir()
    video.write_bytes(b"a" * 32)
    payload = {
        "file_path": str(video),
        "duration": 10.0,
        "width": 1280,
        "height": 720,
        "fps": 30,
        "format": "mov,mp4",
        "size": 32,
        "codec": "h264",
        "is_vfr": False,
        "bitrate_str": "1.0 Mbps",
        "dar": "16:9",
        "sar": "1:1",
        "color_space": "bt709",
        "is_all_intra": True,
    }
    body = {"projectKey": "demo", "path": str(video)}
    with patch("litpose_app.routes.ffprobe.run_ffprobe") as mock_run:
        mock_run.return_value = payload
        first = client.post("/app/v0/rpc/ffprobe", json=body)
        assert first.status_code == 200, first.text
        assert first.json()["is_all_intra"] is True
        second = client.post("/app/v0/rpc/ffprobe", json=body)
        assert second.json()["is_all_intra"] is True
        assert mock_run.call_count == 1

        video.write_bytes(b"b" * 8)
        mock_run.return_value = {**payload, "is_all_intra": False, "width": 10}
        third = client.post("/app/v0/rpc/ffprobe", json=body)
        assert third.status_code == 200, third.text
        assert third.json()["is_all_intra"] is False
        assert third.json()["width"] == 10
        assert mock_run.call_count == 2


def test_ffprobe_not_mp4(client: TestClient, register_project):
    project_key = "test_proj"
    register_project(project_key)

    response = client.post(
        "/app/v0/rpc/ffprobe",
        json={
            "projectKey": project_key,
            "path": "test_video.avi",
        }
    )
    assert response.status_code == 403
    assert "Only mp4 files are supported" in response.json()["detail"]


def _probe_with_rate(avg_frame_rate: str) -> dict:
    from litpose_app.routes.ffprobe import run_ffprobe

    metadata = {
        "format": {"duration": "10.0", "size": "1000", "format_name": "mp4"},
        "streams": [
            {
                "codec_name": "h264",
                "width": 64,
                "height": 48,
                "avg_frame_rate": avg_frame_rate,
                "r_frame_rate": avg_frame_rate,
            }
        ],
        "frames": [{"pict_type": "I"}],
    }
    with patch("subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0, stdout=json.dumps(metadata))
        return run_ffprobe("dummy.mp4")


def test_fps_keeps_ntsc_rates_exact():
    """29.97, 23.976 and 59.94 fps are not rounded to whole numbers (#222)."""
    assert _probe_with_rate("30000/1001")["fps"] == 30000 / 1001
    assert _probe_with_rate("24000/1001")["fps"] == 24000 / 1001
    assert _probe_with_rate("60000/1001")["fps"] == 60000 / 1001
    assert _probe_with_rate("30/1")["fps"] == 30
    assert _probe_with_rate("0/0")["fps"] == 0


def test_endpoint_returns_fractional_fps(client: TestClient, register_project):
    data_dir = register_project("demo")
    video = data_dir / "videos" / "ntsc.mp4"
    video.parent.mkdir()
    video.write_bytes(b"a" * 32)
    body = {"projectKey": "demo", "path": str(video)}
    with patch("litpose_app.routes.ffprobe.run_ffprobe") as mock_run:
        mock_run.return_value = {
            "file_path": str(video),
            "duration": 10.0,
            "width": 64,
            "height": 48,
            "fps": 30000 / 1001,
            "format": "mov,mp4",
            "size": 32,
            "codec": "h264",
            "is_vfr": False,
            "bitrate_str": "N/A",
            "dar": "",
            "sar": "",
            "color_space": "",
            "is_all_intra": True,
        }
        response = client.post("/app/v0/rpc/ffprobe", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["fps"] == 30000 / 1001


def test_probe_cached_before_exact_fps_is_probed_again(
    client: TestClient, register_project
):
    """A probe stored by an older app (fps rounded to 30) is not reused (#222)."""
    from litpose_app.project_cache import store_video_probe

    data_dir = register_project("demo")
    video = data_dir / "videos" / "ntsc.mp4"
    video.parent.mkdir()
    video.write_bytes(b"a" * 32)
    fresh = {
        "file_path": str(video),
        "duration": 10.0,
        "width": 64,
        "height": 48,
        "fps": 30000 / 1001,
        "format": "mov,mp4",
        "size": 32,
        "codec": "h264",
        "is_vfr": False,
        "bitrate_str": "N/A",
        "dar": "",
        "sar": "",
        "color_space": "",
        "is_all_intra": True,
    }
    # What 2.4.4.0 stored for this file: the same record, with fps rounded.
    store_video_probe(data_dir, video, {**fresh, "fps": 30})
    cache = data_dir / ".project-cache" / "video-probes.json"
    stored = json.loads(cache.read_text())
    for record in stored["entries"].values():
        record.pop("probe_version", None)
    cache.write_text(json.dumps(stored))

    body = {"projectKey": "demo", "path": str(video)}
    with patch("litpose_app.routes.ffprobe.run_ffprobe") as mock_run:
        mock_run.return_value = fresh
        response = client.post("/app/v0/rpc/ffprobe", json=body)
        assert response.status_code == 200, response.text
        assert response.json()["fps"] == 30000 / 1001
        assert mock_run.call_count == 1
        # The new probe is stored and reused.
        again = client.post("/app/v0/rpc/ffprobe", json=body)
        assert again.json()["fps"] == 30000 / 1001
        assert mock_run.call_count == 1

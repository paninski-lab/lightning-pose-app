from pathlib import PureWindowsPath

from fastapi import FastAPI
from fastapi.testclient import TestClient

from litpose_app.routes import rglob


def test_rglob_returns_posix_relative_paths_for_windows(monkeypatch):
    class WindowsEntry:
        def relative_to(self, base):
            return PureWindowsPath(r"videos\test_vid.mp4")

    class WindowsGlob:
        def glob(self, pattern, flags):
            return [WindowsEntry()]

    monkeypatch.setattr(rglob.w, "Path", lambda base: WindowsGlob())
    assert rglob._rglob(".", pattern="**/*")[0]["path"] == "videos/test_vid.mp4"
    app = FastAPI()
    app.include_router(rglob.router)
    response = TestClient(app).post(
        "/app/v0/rpc/rglob", json={"baseDir": ".", "pattern": "**/*"}
    )
    assert response.status_code == 200
    assert response.json()["entries"][0]["path"] == "videos/test_vid.mp4"

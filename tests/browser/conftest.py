from __future__ import annotations

import os
import socket
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import URLError
from urllib.request import urlopen

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
TEST_PASSWORD_HASH = (
    "pbkdf2_sha256$200000$00112233445566778899aabbccddeeff$"
    "efa7a5e4f1c73db032804eefcbe960f3c8f1936e97210218e92bc89a898ef4fc"
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="session")
def test_server():
    """Run each browser scenario against a disposable SQLite-backed uvicorn app."""
    with TemporaryDirectory(prefix="eventpl-browser-") as temp_dir:
        database = Path(temp_dir) / "browser.sqlite3"
        port = _free_port()
        base = f"http://127.0.0.1:{port}"
        env = os.environ.copy()
        env.update(
            {
                "DATABASE_URL": f"sqlite:///{database}",
                "SECRET_KEY": "browser-test-secret-key-only",
                "ADMIN_USERNAME": "admin",
                "ADMIN_PASSWORD_HASH": TEST_PASSWORD_HASH,
                "ENVIRONMENT": "development",
                "PUBLIC_BASE_URL": base,
                "SESSION_HTTPS_ONLY": "false",
            }
        )
        process = subprocess.Popen(
            [
                "uv",
                "run",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            cwd=PROJECT_ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    details = process.stderr.read() if process.stderr else ""
                    raise RuntimeError(f"Browser test server exited early: {details}")
                try:
                    with urlopen(f"{base}/admin/login", timeout=1) as response:
                        if response.status == 200:
                            break
                except (OSError, URLError):
                    time.sleep(0.05)
            else:
                raise RuntimeError("Timed out waiting for the browser test server")
            yield base
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


@pytest.fixture(scope="session")
def base_url(test_server):
    return test_server


@pytest.fixture
def browser_context_args(browser_context_args, base_url):
    return {**browser_context_args, "base_url": base_url}

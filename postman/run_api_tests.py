#!/usr/bin/env python3
"""Run the Postman collection with Newman against throwaway local servers.

    python postman/run_api_tests.py            regression suite (used in CI)
    python postman/run_api_tests.py --defects  known-defect checks (expected to fail until fixed)

Servers start with OPENAI_API_KEY blank, so no paid OpenAI call is made, and with a temporary media folder.
Needs Node.js for Newman (fetched with npx on first run).
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
POSTMAN = ROOT / "postman"
COLLECTION = POSTMAN / "vinted-listing-assistant.postman_collection.json"
ENVIRONMENT = POSTMAN / "local.postman_environment.json"
RESULTS = POSTMAN / "results"
API_TOKEN = "local-test-token"
NEWMAN = os.environ.get("NEWMAN_BIN") or "newman"


def lan_ip() -> str | None:
    """This machine's non-loopback address, used to test token-protected remote access."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 80))  # no packet is sent for UDP connect
            ip = s.getsockname()[0]
        return None if ip.startswith("127.") else ip
    except OSError:
        return None


def start_server(port: int, media_dir: Path, allowed_hosts: list[str], **extra: str) -> subprocess.Popen:
    env = {
        **os.environ,
        # Blank values win over .env because python-dotenv does not override existing variables.
        "OPENAI_API_KEY": "",
        "LISTIFY_MEDIA_DIR": str(media_dir),
        "LISTIFY_API_TOKEN": API_TOKEN,
        "LISTIFY_ALLOWED_HOSTS": ",".join(allowed_hosts),  # comma-separated since the AWS config change
        "LISTIFY_ENABLE_DOCS": "false",
        "LISTIFY_RATE_LIMIT_GENERATIONS_PER_WINDOW": "500",
        "LISTIFY_RATE_LIMIT_UPLOADS_PER_WINDOW": "500",
        **extra,
    }
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "listify.webapp.app:app", "--host", "0.0.0.0", "--port", str(port)],
        cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    deadline = time.time() + 20
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"Server on port {port} exited:\n{proc.stdout.read()}")
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as res:
                if res.status == 200:
                    return proc
        except OSError:
            time.sleep(0.2)
    proc.kill()
    raise RuntimeError(f"Server on port {port} did not start in time")


def newman_command() -> list[str]:
    if shutil.which(NEWMAN):
        return [shutil.which(NEWMAN)]
    npx = shutil.which("npx") or shutil.which("npx.cmd")
    if not npx:
        sys.exit("Newman needs Node.js. Install Node, or `npm install -g newman`.")
    return [npx, "--yes", "newman@6"]


def run_folders(label: str, folders: list[str], env_vars: dict[str, str]) -> int:
    cmd = [*newman_command(), "run", str(COLLECTION), "-e", str(ENVIRONMENT), "--working-dir", str(POSTMAN),
           "--reporters", "cli,junit", "--reporter-junit-export", str(RESULTS / f"{label}.xml")]
    for folder in folders:
        cmd += ["--folder", folder]
    for key, value in env_vars.items():
        cmd += ["--env-var", f"{key}={value}"]
    return subprocess.call(cmd)


def main() -> int:
    defects_mode = "--defects" in sys.argv
    RESULTS.mkdir(exist_ok=True)
    ip = lan_ip()
    hosts = ["127.0.0.1", "localhost", *([ip] if ip else [])]
    env_vars = {"apiToken": API_TOKEN, "remoteUrl": f"http://{ip}:8100" if ip else ""}
    servers: list[subprocess.Popen] = []
    with tempfile.TemporaryDirectory(prefix="listify-api-tests-") as tmp:
        try:
            servers.append(start_server(8100, Path(tmp) / "media", hosts))
            if defects_mode:
                code = run_folders("known-defects", ["Known defects"], env_vars)
                print("\nKnown-defect checks finished. Each failing assertion is a defect still open.")
                return 0

            servers.append(start_server(8101, Path(tmp) / "media-limited", hosts,
                                        LISTIFY_RATE_LIMIT_GENERATIONS_PER_WINDOW="2"))
            folders = ["Health and UI", "Generate description", "Upload", "Rate limiting"]
            if ip:
                folders.insert(3, "Remote access")
            else:
                print("WARNING: no network address found, skipping the Remote access folder.")
            code = run_folders("regression", folders, env_vars)
            return code
        finally:
            for proc in servers:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()


if __name__ == "__main__":
    sys.exit(main())

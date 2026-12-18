import configparser
import os
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEPLOY = REPO / "deploy"


def _unit(text: str) -> configparser.ConfigParser:
    cp = configparser.ConfigParser(strict=False, interpolation=None)
    cp.optionxform = str
    cp.read_string(text)
    return cp


def test_service_file_uses_port_8766_and_autodeals_serve():
    svc = _unit((DEPLOY / "auto-deals.service").read_text())["Service"]
    assert svc["ExecStart"].split()[1:] == ["run", "autodeals", "serve", "--port", "8766"]
    assert svc["Restart"] == "on-failure" and svc["Environment"] == "PYTHONUNBUFFERED=1"


def test_install_renders_repo_path_and_absolute_uv():
    env = {**os.environ, "UV": "/opt/bin/uv"}
    out = subprocess.run(["bash", str(DEPLOY / "install.sh"), "--print"], env=env, check=True,
                         capture_output=True, text=True).stdout
    cp = _unit(out)
    assert cp["Service"]["WorkingDirectory"] == str(REPO)
    assert cp["Service"]["ExecStart"] == "/opt/bin/uv run autodeals serve --port 8766"
    assert cp["Install"]["WantedBy"] == "default.target"
    assert "@" not in out


def test_scripts_are_executable_valid_bash_and_user_scoped():
    for name in ("install.sh", "uninstall.sh"):
        p = DEPLOY / name
        assert p.stat().st_mode & 0o111, f"{name} not executable"
        subprocess.run(["bash", "-n", str(p)], check=True)
    s = (DEPLOY / "install.sh").read_text()
    assert "set -euo pipefail" in s and "sudo" not in s
    assert "systemctl --user daemon-reload" in s and "systemctl --user enable" in s
    assert "auto-deals.service" in s and "8766" in s
    u = (DEPLOY / "uninstall.sh").read_text()
    assert "systemctl --user disable --now" in u and "daemon-reload" in u and "auto-deals.service" in u

"""Stage the original files in a throwaway home and start a private session bus."""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from xml.sax.saxutils import escape

TESTS = Path(__file__).resolve().parent
TOOL = TESTS.parent / "wemeet-niri.py"
PYTHON = [sys.executable, "-IB"]

# The only activatable service is the copy of wemeet-niri.py staged below.
BUS = """<busconfig>
  <type>session</type>
  <listen>unix:tmpdir=/tmp</listen>
  <auth>EXTERNAL</auth>
  <servicedir>{services}</servicedir>
  <policy context="default">
    <allow send_destination="*"/>
    <allow receive_sender="*"/>
    <allow own="*"/>
  </policy>
</busconfig>"""

STAGE = """
from pathlib import Path
import runpy, sys
for path, data in runpy.run_path(sys.argv[1])["files"]().items():
    assert path.is_relative_to(Path.home())
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(data)
"""


def run(mode):
    with TemporaryDirectory(prefix="wemeet-bus-") as tmp:
        home = Path(tmp).resolve()
        env = {
            "PATH": "/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "HOME": str(home),
            "XDG_CURRENT_DESKTOP": "niri",
            "XDG_CONFIG_HOME": str(home / "config"),
            "XDG_DATA_HOME": str(home / "data"),
            "XDG_CONFIG_DIRS": str(home / "etc"),
            "XDG_DATA_DIRS": str(home / "share"),
            "XDG_RUNTIME_DIR": str(home / "run"),
            "XDG_CACHE_HOME": str(home / "cache"),
            "GSETTINGS_BACKEND": "memory",
            "GSETTINGS_SCHEMA_DIR": "/usr/share/glib-2.0/schemas",
            "DBUS_SYSTEM_BUS_ADDRESS": "unix:path=" + str(home / "no-system-bus"),
        }
        (home / "run").mkdir(mode=0o700)
        for prefix, filename, content in (
            ("config", "portals.conf", "org.freedesktop.impl.portal.FileChooser=kde"),
            ("share", "niri-portals.conf", "default=none"),
        ):
            conf = home / prefix / "xdg-desktop-portal" / filename
            conf.parent.mkdir(parents=True)
            conf.write_text(f"[preferred]\n{content}\n")

        subprocess.run([*PYTHON, "-c", STAGE, TOOL], cwd=home, env=env, check=True)
        config = home / "session.conf"
        services = escape(str(home / "data/dbus-1/services"))
        config.write_text(BUS.format(services=services))
        print(f"Private D-Bus session ({mode})", flush=True)
        # Keep daemon chatter, including paths and unrelated missing portal
        # services, out of successful test output. Show diagnostics on failure.
        result = subprocess.run(
            ["dbus-run-session", f"--config-file={config}", "--", *PYTHON,
             TESTS / "portal_case.py", mode],
            cwd=home, env=env, stderr=subprocess.PIPE, text=True, timeout=45,
        )
        if result.returncode:
            sys.stderr.write(result.stderr)
            result.check_returncode()


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:] not in ([], ["--frontend"]):
        sys.exit("usage: run_bus.py [--frontend]")
    run("frontend" if sys.argv[1:] else "backend")

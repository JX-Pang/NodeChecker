import os
import sys


APP_NAME = "NodeChecker"
APP_VERSION = "1.0.0"


def get_base_dir() -> str:
    """Return directory containing executable (frozen) or project root (dev)."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def get_resource_path(*parts: str) -> str:
    """Locate bundled read-only resources in both dev and PyInstaller onedir mode."""
    candidates = []
    if hasattr(sys, "_MEIPASS"):
        candidates.append(os.path.join(sys._MEIPASS, *parts))
    base = get_base_dir()
    candidates.append(os.path.join(base, *parts))
    candidates.append(os.path.join(base, "_internal", *parts))
    for p in candidates:
        if os.path.exists(p):
            return p
    return candidates[0]


def get_mihomo_path() -> str:
    return get_resource_path("bin", "mihomo.exe")


def get_ui_dir() -> str:
    return get_resource_path("ui")


def get_data_dir() -> str:
    local_app_data = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    path = os.path.join(local_app_data, APP_NAME)
    os.makedirs(path, exist_ok=True)
    return path


def get_reports_dir() -> str:
    path = os.path.join(get_data_dir(), "reports")
    os.makedirs(path, exist_ok=True)
    return path


def get_temp_dir() -> str:
    path = os.path.join(get_data_dir(), "temp")
    os.makedirs(path, exist_ok=True)
    return path

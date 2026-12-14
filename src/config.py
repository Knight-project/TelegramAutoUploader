"""
config.py — load/save config.json next to the data folder.
"""
import json, os, pathlib, sys

DATA_DIR = (
    pathlib.Path(sys.executable).parent / "data"
    if getattr(sys, "frozen", False)
    else pathlib.Path(__file__).parent.parent / "data"
)
CONFIG_PATH = DATA_DIR / "config.json"

_DEFAULTS = {
    "api_id": "",
    "api_hash": "",
    "phone": "",
    "session_name": "autotelegram",
    "watched_folders": [],
    "auto_start": False,
    "minimize_to_tray": True,
    "ignore_patterns": ".tmp,.part,.crdownload,.download,Thumbs.db,.DS_Store",
    "allowed_extensions": "",
}


def should_skip_file(filepath: str, cfg: dict | None = None) -> bool:
    """Return True if filepath matches ignore_patterns or fails allowed_extensions."""
    if cfg is None:
        cfg = load()
    name = pathlib.Path(filepath).name.lower()
    if not name or name.startswith("~$"):
        return True
    raw_ign = str(cfg.get("ignore_patterns", "") or "")
    for pat in (p.strip().lower() for p in raw_ign.split(",") if p.strip()):
        if pat.startswith("."):
            if name.endswith(pat):
                return True
        elif name == pat:
            return True
    raw_allow = str(cfg.get("allowed_extensions", "") or "")
    allows = [
        (p.strip().lower() if p.strip().startswith(".") else "." + p.strip().lower())
        for p in raw_allow.split(",") if p.strip()
    ]
    if allows and not any(name.endswith(ext) for ext in allows):
        return True
    return False


def load() -> dict:
    if CONFIG_PATH.exists():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {**_DEFAULTS, **data}
        except (json.JSONDecodeError, OSError):
            pass
    return dict(_DEFAULTS)


def save(cfg: dict):
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = CONFIG_PATH.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp_path, CONFIG_PATH)

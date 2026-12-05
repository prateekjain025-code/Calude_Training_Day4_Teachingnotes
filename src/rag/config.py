from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
OVERRIDE_PATH = ROOT / "config.override.yaml"   # written by the admin dashboard; merged over config.yaml


def _merge(base: dict, over: dict) -> dict:
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def load_config(path: str | Path | None = None, overrides: bool = True) -> dict:
    with open(path or ROOT / "config.yaml") as f:
        cfg = yaml.safe_load(f)
    if overrides and path is None and OVERRIDE_PATH.exists():
        cfg = _merge(cfg, yaml.safe_load(OVERRIDE_PATH.read_text()) or {})
    return cfg

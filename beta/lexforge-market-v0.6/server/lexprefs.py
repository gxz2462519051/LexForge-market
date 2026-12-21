"""仅保存非敏感 UI 偏好（收藏、主题、保密模式、个人备注）。绝不持久化检索词、案情或凭据。"""
from __future__ import annotations

import json
import os
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path

ROOT = Path.home() / ".zh-assist" / "settings"
PRODUCT = "market-v2"


def validate(values: dict) -> dict:
    if not isinstance(values, dict):
        raise ValueError("偏好格式无效")

    def str_list(v, limit: int) -> bool:
        return (
            isinstance(v, list)
            and len(v) <= limit
            and all(isinstance(x, str) and len(x) <= 200 and x.isprintable() for x in v)
        )

    def notes_map(v) -> bool:
        return (
            isinstance(v, dict)
            and len(v) <= 100
            and all(
                isinstance(k, str)
                and 1 <= len(k) <= 140
                and isinstance(val, str)
                and len(val) <= 300
                for k, val in v.items()
            )
        )

    rules = {
        "stars": lambda v: str_list(v, 200),
        "theme": lambda v: v in ("auto", "light", "dark"),
        "privacy": lambda v: isinstance(v, bool),
        "scope": lambda v: v in ("both", "local"),
        "notes": notes_map,
    }
    for k, v in values.items():
        if k not in rules or not rules[k](v):
            raise ValueError(f"不支持的偏好项: {k}")
    return values


@contextmanager
def locked(path: Path):
    with path.open("a+b") as stream:
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            if os.name == "nt":
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)


def write_atomic(path: Path, raw: bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def preferences(host: str, payload: str = "") -> dict:
    if host not in ("Codex", "Antigravity"):
        host = "Antigravity"
    path = ROOT / f"{PRODUCT}-{host}.json"
    backup = path.with_suffix(".bak")
    try:
        ROOT.mkdir(exist_ok=True, parents=True)
        with locked(path.with_suffix(".lock")):
            doc = {"version": 2, "rev": "", "values": {"stars": [], "theme": "auto", "privacy": True, "scope": "both", "notes": {}}}
            restored = False
            if path.exists():
                try:
                    loaded = json.loads(path.read_bytes())
                    if isinstance(loaded, dict) and loaded.get("version") == 2 and isinstance(loaded.get("values"), dict):
                        validate(loaded["values"])
                        doc["values"].update(loaded["values"])
                        doc["rev"] = str(loaded.get("rev") or "")
                except Exception:
                    if backup.exists():
                        loaded = json.loads(backup.read_bytes())
                        doc["values"].update(validate(loaded.get("values", {})))
                        doc["rev"] = str(loaded.get("rev") or "")
                        restored = True
            if payload:
                patch = json.loads(payload)
                if not isinstance(patch, dict) or patch.get("rev", doc["rev"]) != doc["rev"]:
                    return {"ok": False, "conflict": True, "error": "设置有新版本，请刷新后重试。"}
                doc["values"].update(validate(patch.get("values", {})))
                doc["rev"] = uuid.uuid4().hex
                if path.exists():
                    write_atomic(backup, path.read_bytes())
                write_atomic(path, json.dumps(doc, ensure_ascii=False, indent=2).encode("utf-8"))
            return {"ok": True, "restored": restored, **doc}
    except Exception as exc:
        return {"ok": False, "error": f"设置暂不可用：{type(exc).__name__}"}

"""Only UI preferences. Never persist queries, prompts, drafts, credentials or consent."""
from pathlib import Path
import json
import os
import tempfile
import uuid
from contextlib import contextmanager

ROOT = Path.home() / ".zh-assist" / "settings"
PRODUCT = "market"


def validate(values):
    if not isinstance(values, dict):
        raise ValueError
    def ids(v, count):
        return (type(v) is list and len(v) <= count and
                all(type(x) is str and len(x) <= 256 and x.isprintable() for x in v))
    rules = {
        "density": lambda v: v in ("auto", "compact", "detail"),
        "start": lambda v: v in ("all", "favorites", "custom", "skills"),
        "recent": lambda v: type(v) is bool,
        "pins": lambda v: ids(v, 3) and len(v) in (0, 3),
        "order": lambda v: ids(v, 256),
    } if PRODUCT == "sidebar" else {
        "stars": lambda v: ids(v, 100),
        "remember": lambda v: type(v) is bool,
        "filters": lambda v: type(v) is list and len(v) == 6 and all(
            type(i) is int and 0 <= i <= limit for i, limit in zip(v, (6, 1, 2, 3, 3, 3))),
    }
    if any(k not in rules or not rules[k](v) for k, v in values.items()):
        raise ValueError
    return values


@contextmanager
def locked(path):
    with path.open("a+b") as stream:
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def write(path, raw):
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def parse(raw):
    d = json.loads(raw)
    if isinstance(d, dict) and "version" in d and d["version"] != 1:
        raise RuntimeError
    if not isinstance(d, dict) or d.get("version") != 1 or type(d.get("rev")) is not str:
        raise ValueError
    return dict(version=1, rev=d["rev"], values=validate(d["values"]))


def preferences(host, payload=""):
    if host not in ("Codex", "Antigravity"):
        raise ValueError
    path = ROOT / f"{PRODUCT}-{host}.json"
    backup = path.with_suffix(".bak")
    try:
        ROOT.mkdir(exist_ok=True, parents=True)
        with locked(path.with_suffix(".lock")):
            doc = dict(version=1, rev="", values={})
            restored = False
            if path.exists():
                raw = path.read_bytes()
                try:
                    doc = parse(raw)
                except (ValueError, KeyError):
                    if not backup.exists():
                        return dict(ok=False, error="设置损坏，原件已保留。请先备份并修复。")
                    doc = parse(backup.read_bytes())
                    write(path.with_suffix(".damaged-"+uuid.uuid4().hex), raw)
                    write(path, backup.read_bytes())
                    restored = True
            if payload:
                patch = json.loads(payload)
                if type(patch) is not dict or patch.get("rev") != doc["rev"]:
                    return dict(ok=False, conflict=True, error="设置有新版本，请重新载入。")
                doc["values"].update(validate(patch["values"]))
                doc["rev"] = uuid.uuid4().hex
                if path.exists():
                    write(backup, path.read_bytes())
                write(path, json.dumps(doc, ensure_ascii=False).encode("utf8"))
            return dict(ok=True, restored=restored, **doc)
    except (KeyError, ValueError, TypeError, RuntimeError, OSError):
        return dict(ok=False, error="设置暂不可用，请检查版本与目录权限。")

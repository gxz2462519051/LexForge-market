"""LexForge 统一插件与技能管理引擎（安全隔离写入 + 本机只读盘点 + 静态体检 + 快照回滚）。"""
from __future__ import annotations

import ast
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import sys
import tempfile
import time
import tomllib
import zipfile
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote, urlsplit

REAL_HOME = Path(os.environ.get("LEXFORGE_REAL_HOME") or Path.home()).resolve()
TEST_PROFILE = Path(os.environ.get("LEXFORGE_TEST_PROFILE") or (REAL_HOME / ".lexforge-beta" / "profile")).resolve()
HOST_SIDE = os.environ.get("LEXFORGE_HOST", "Antigravity")

# 所有写操作严格限定在隔离测试目录内，严禁触碰真实私人版或正式配置
ISO_AGENTS_SKILLS = TEST_PROFILE / ".agents" / "skills"
ISO_CODEX_SKILLS = TEST_PROFILE / ".codex" / "skills"
ISO_GEM_SKILLS = TEST_PROFILE / ".gemini" / "config" / "skills"
ISO_GEM_PLUGINS = TEST_PROFILE / ".gemini" / "config" / "plugins"
ISO_CODEX_CFG = TEST_PROFILE / ".codex" / "config.toml"
STORE = TEST_PROFILE / ".zh-assist" / "market" / "history"
LOCK_DIR = TEST_PROFILE / ".zh-assist" / "market"

SERVER_DIR = Path(__file__).resolve().parent / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

DOC_EXT = (".md", ".txt", ".json", ".csv", ".tsv", ".rst", ".yaml", ".yml")
CODE_EXT = (".py", ".js", ".mjs")
PROTECTED_PLUGINS = {"cn-plugin-market", "quick-commands", "cn-quick-tray", "cn-market-ui", "lexforge-market-beta"}

_pending_skills: dict[str, tuple] = {}
_pending_mcps: dict[str, tuple] = {}


class Conflict(Exception):
    pass


class SelectSkill(Exception):
    pass


def require(ok: bool, msg: str) -> None:
    if not ok:
        raise Conflict(msg)


def valid_id(s: str) -> bool:
    return isinstance(s, str) and bool(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}", s)) and not Path(s).is_reserved()


def is_plain(p: Path) -> bool:
    return not (p.is_symlink() or p.is_junction())


def digest_files(files: dict[str, bytes]) -> str:
    manifest = {k: hashlib.sha256(v).hexdigest() for k, v in files.items()}
    return hashlib.sha256(json.dumps(manifest, sort_keys=True).encode("utf-8")).hexdigest()


def read_tree(p: Path) -> dict[str, bytes]:
    require(p.is_dir() and is_plain(p), "目录异常，已停止操作")
    result: dict[str, bytes] = {}
    for f in p.rglob("*"):
        require(is_plain(f), "目录包含符号链接，已停止操作")
        if f.is_file():
            result[f.relative_to(p).as_posix()] = f.read_bytes()
    return result


def parse_frontmatter_field(md: str, key: str) -> str:
    m = re.search(r"(?m)^" + re.escape(key) + r":[ \t]*([^\r\n]+)", md)
    return m[1].strip(" '\"") if m else ""


@contextmanager
def file_lock():
    LOCK_DIR.mkdir(parents=True, exist_ok=True)
    lock_file = LOCK_DIR / "install.lock"
    with lock_file.open("a+b") as f:
        f.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            yield
        finally:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def detect_runtimes() -> dict[str, bool]:
    """检测本机常用运行时是否可用，用于详情页环境就绪状态展示。"""
    result = {}
    for cmd in ("python", "uv", "uvx", "node", "npx", "git", "pandoc"):
        exe = shutil.which(cmd)
        result[cmd] = bool(exe and "windowsapps" not in exe.lower())
    return result


def _load_skill_receipts() -> dict[str, dict]:
    if not STORE.exists():
        return {}
    out = {}
    for f in STORE.glob("*.json"):
        if valid_id(f.stem):
            try:
                out[f.stem] = json.loads(f.read_text("utf-8"))
            except Exception:
                pass
    return out


def _load_mcp_receipts() -> dict[str, dict]:
    d = STORE / "_mcp"
    if not d.exists():
        return {}
    out = {}
    for f in d.glob("*.json"):
        if valid_id(f.stem):
            try:
                out[f.stem] = json.loads(f.read_text("utf-8"))
            except Exception:
                pass
    return out


def _previous_value(rec: dict, key: str) -> str | None:
    events = rec.get("events") or []
    cur = rec.get(key)
    for ev in reversed(events):
        if ev.get(key) and ev.get(key) != cur:
            return ev[key]
    return None


def _target_skill_dir(scope: str, name: str) -> Path:
    if scope == "local":
        return (ISO_GEM_SKILLS if HOST_SIDE == "Antigravity" else ISO_CODEX_SKILLS) / name
    return ISO_AGENTS_SKILLS / name


def inventory() -> list[dict]:
    """返回完整本机清单：包含测试隔离区市场托管项 + 真实本机只读受保护项（私人版/外部插件）。"""
    rows: list[dict] = []
    seen_keys: set[str] = set()

    # 1. 市场托管的技能（隔离区）
    s_recs = _load_skill_receipts()
    for name, rec in s_recs.items():
        scope = rec.get("scope", "both")
        active = bool(rec.get("active"))
        dest = _target_skill_dir(scope, name)
        desc = ""
        title = name
        if active and (dest / "SKILL.md").exists():
            md = (dest / "SKILL.md").read_text("utf-8-sig", errors="replace")
            title = parse_frontmatter_field(md, "name") or name
            desc = parse_frontmatter_field(md, "description")[:260]
        rows.append({
            "id": name,
            "name": title,
            "type": "技能",
            "managed": True,
            "protected": False,
            "active": active,
            "scope": scope,
            "state": ("双端共享" if scope == "both" else f"仅 {HOST_SIDE}") if active else "已归档",
            "desc": desc or ("已归档，可随时一键恢复" if not active else "由 LexForge 市场托管（测试隔离目录）"),
            "origin": rec.get("origin", ""),
            "hash": (rec.get("hash") or "")[:16],
            "version": len(rec.get("events") or []),
            "canRollback": bool(active and _previous_value(rec, "hash")),
            "location": str(dest) if active else "隔离归档库",
            "hostNote": "文件已落盘并通过校验，宿主加载状态需在新会话中确认",
        })
        seen_keys.add(f"skill:{name.lower()}")

    # 2. 市场托管的 MCP（隔离区）
    m_recs = _load_mcp_receipts()
    for name, rec in m_recs.items():
        active = bool(rec.get("active"))
        scope = rec.get("scope", "both")
        rows.append({
            "id": name,
            "name": name,
            "type": "MCP",
            "managed": True,
            "protected": False,
            "active": active,
            "scope": scope,
            "state": ("双端已登记" if scope == "both" else f"仅 {HOST_SIDE}") if active else "已移除",
            "desc": f"HTTPS 服务地址：{rec.get('url', '')}",
            "origin": rec.get("url", ""),
            "version": len(rec.get("events") or []),
            "canRollback": bool(active and _previous_value(rec, "url")),
            "location": "隔离配置目录",
            "hostNote": "配置已写入测试隔离区，未影响真实环境",
        })
        seen_keys.add(f"mcp:{name.lower()}")

    # 3. 只读盘点本机真实 Antigravity 插件与私人版（严格受保护，绝不覆盖/卸载）
    real_gem_plugins = REAL_HOME / ".gemini" / "config" / "plugins"
    if real_gem_plugins.is_dir():
        for pdir in sorted(real_gem_plugins.iterdir()):
            if not pdir.is_dir() or not is_plain(pdir):
                continue
            pjson = pdir / "plugin.json"
            if not pjson.exists():
                continue
            try:
                meta = json.loads(pjson.read_text("utf-8-sig"))
                pname = str(meta.get("name") or pdir.name)
                is_private = pname in PROTECTED_PLUGINS
                rows.append({
                    "id": pname,
                    "name": str(meta.get("displayName") or pname),
                    "type": "插件",
                    "managed": False,
                    "protected": True,
                    "active": True,
                    "scope": "Antigravity",
                    "state": "私人版 · 受保护" if is_private else "本机已有 · 只读",
                    "desc": str(meta.get("description") or "Antigravity 本机已安装插件（原渠道维护）")[:220],
                    "origin": f"v{meta.get('version', '—')}",
                    "version": meta.get("version", "—"),
                    "canRollback": False,
                    "location": "Antigravity 真实插件目录（只读保护）",
                    "hostNote": "由原渠道维护，测试市场严禁修改、覆盖或卸载",
                })
                seen_keys.add(f"plugin:{pname.lower()}")
            except Exception:
                pass

    # 4. 只读盘点本机真实共享与个人技能
    for label, base in [
        ("本机共享技能 · 只读", REAL_HOME / ".agents" / "skills"),
        ("Antigravity 个人技能 · 只读", REAL_HOME / ".gemini" / "config" / "skills"),
        ("Codex 个人技能 · 只读", REAL_HOME / ".codex" / "skills"),
    ]:
        if not base.is_dir():
            continue
        for f in sorted(base.glob("*/SKILL.md")):
            sname = f.parent.name
            if f"skill:{sname.lower()}" in seen_keys or sname.startswith("."):
                continue
            try:
                md = f.read_text("utf-8-sig", errors="replace")
                rows.append({
                    "id": sname,
                    "name": parse_frontmatter_field(md, "name") or sname,
                    "type": "技能",
                    "managed": False,
                    "protected": True,
                    "active": True,
                    "scope": label,
                    "state": label,
                    "desc": (parse_frontmatter_field(md, "description") or "本机已有技能（原渠道维护）")[:220],
                    "origin": "本机已有目录",
                    "canRollback": False,
                    "location": "本机真实目录（只读保护）",
                    "hostNote": "已有技能受保护，市场不会覆盖或移除",
                })
                seen_keys.add(f"skill:{sname.lower()}")
            except Exception:
                pass

    return rows


def _choose_skill_dir(paths: list[str], repo: str, branch: str, sub: str) -> str:
    found = sorted(set(p for p in paths if p.startswith(sub) and p.split("/")[-1] == "SKILL.md"))
    require(bool(found), "此目录未找到 SKILL.md，请核对分支与子目录")
    if len(found) == 1:
        return found[0][:-8]
    opts = []
    for p in found:
        if not re.fullmatch(r"[\w./-]+", p) or any(v in (".", "..", "") for v in p.split("/")):
            continue
        if any(q != p and q.startswith(p[:-8]) for q in found):
            continue
        url = f"url:https://github.com/{repo}/blob/{branch}/{p}"
        if len(url) <= 304:
            opts.append({"path": p, "origin": url})
    require(bool(opts), "没有可独立安装的子技能目录")
    raise SelectSkill(opts[:80], len(opts))


def _download_github_zip(client, repo: str, branch: str, sub: str) -> dict[str, bytes]:
    buf = io.BytesIO()
    with client.stream("GET", f"https://codeload.github.com/{repo}/zip/{branch}") as r:
        r.raise_for_status()
        for part in r.iter_bytes():
            require(buf.tell() + len(part) <= 12_000_000, "仓库体积超过安全下载上限（12MB）")
            buf.write(part)
    with zipfile.ZipFile(buf) as z:
        entries = [(x.filename.partition("/")[2], x) for x in z.infolist() if not x.is_dir()]
        sub = _choose_skill_dir([s for s, _ in entries], repo, branch, sub)
        entries = [(s[len(sub):], x) for s, x in entries if s.startswith(sub)]
        require(0 < len(entries) <= 40 and sum(x.file_size for _, x in entries) < 4_000_000, "目录为空或文件数超限")
        require(
            len(set(s.casefold() for s, _ in entries)) == len(entries)
            and all((x.external_attr >> 28) != 10 and s.lower().endswith(DOC_EXT + CODE_EXT) for s, x in entries),
            "目录包含不支持的二进制、符号链接或重名文件",
        )
        return {s: z.read(x) for s, x in entries}


def download_skill(origin: str) -> dict[str, bytes]:
    import httpx
    provider, _, item = origin.partition(":")
    require(provider == "url" or valid_id(item), "来源标识格式不支持")
    files: dict[str, bytes] = {}
    if provider == "tx":
        with httpx.stream("GET", "https://api.skillhub.cn/api/v1/download", params={"slug": item}, timeout=14, follow_redirects=True) as r:
            r.raise_for_status()
            require(r.url.scheme == "https", "下载地址不安全")
            buf = io.BytesIO()
            for part in r.iter_bytes():
                require(buf.tell() + len(part) < 8_000_000, "包体积过大，请人工核对")
                buf.write(part)
        with zipfile.ZipFile(buf) as z:
            require(len(z.filelist) <= 120 and sum(f.file_size for f in z.filelist) < 12_000_000, "包内文件数量超限")
            for f in z.filelist:
                require((f.external_attr >> 28) != 10 and f.filename not in files, "包内含链接或重名文件")
                if not f.is_dir():
                    files[f.filename] = z.read(f)
    elif provider in ("url", "gh"):
        if provider == "url":
            clean = re.sub(r"\.git/?$", "", re.split(r"[?#]", item)[0])
            m = re.fullmatch(
                r"https://github\.com/([a-zA-Z0-9_-]+/[a-zA-Z0-9_.-]+)(?:/(?:tree|blob)/([\w.-]+)(?:/([\w./-]+))?)?/?",
                clean.rstrip("/"),
            )
            require(bool(m) and len(clean) <= 300 and not any(y in ("..", ".") for y in clean.split("/")), "请输入有效的公开 GitHub 技能目录链接")
            repo, ref, path = m.groups()
            branch = quote(ref or "HEAD", safe="")
            sub = (path or "").removesuffix("SKILL.md").strip("/")
            sub = (sub + "/") if sub else ""
        else:
            curated = json.loads((SERVER_DIR / "curated_skills.json").read_text("utf-8-sig"))
            x = next((v for v in curated if v.get("skill_dir") == item), None)
            require(bool(x) and bool(re.fullmatch(r"[\w.-]+/[\w.-]+", x.get("repo", ""))), "未找到该精选技能的源码目录")
            repo = x["repo"]
            branch = quote(x.get("branch") or "main", safe="")
            sub = (x.get("subpath") or "").strip("/")
            sub = (sub + "/") if sub else ""
        with httpx.Client(timeout=12) as c:
            r = c.get(f"https://api.github.com/repos/{repo}/git/trees/{branch}?recursive=1")
            if r.status_code in (403, 429) and "rate limit" in r.text.lower():
                return _download_github_zip(c, repo, branch, sub)
            r.raise_for_status()
            data = r.json()
            require(not data.get("truncated"), "仓库目录树过大，请指定子目录链接")
            sub = _choose_skill_dir([v["path"] for v in data["tree"]], repo, branch, sub)
            entries = [v for v in data["tree"] if v["path"].startswith(sub) and v["type"] != "tree"]
            require(0 < len(entries) <= 40 and sum(v.get("size", 0) for v in entries) < 4_000_000, "未找到完整目录或体积超限")
            require(all(v["mode"] in ("100644", "100755") and v["path"].lower().endswith(DOC_EXT + CODE_EXT) for v in entries), "目录含未支持文件类型，请人工审阅")
            for v in entries:
                resp = c.get(f"https://raw.githubusercontent.com/{repo}/{data['sha']}/{quote(v['path'])}")
                resp.raise_for_status()
                files[v["path"][len(sub):]] = resp.content
    else:
        raise Conflict("不支持的来源类型")
    return files


def _review_files(files: dict[str, bytes]) -> tuple[str, str]:
    seen: set[str] = set()
    require(len(files) <= 120 and sum(map(len, files.values())) < 12_000_000, "超出审核容量上限")
    for path in files:
        require(path.casefold() not in seen and len(path) < 180, "包内存在重名或过长路径")
        seen.add(path.casefold())
        for part in path.split("/"):
            require(bool(re.fullmatch(r"[\w ()-][\w. ()-]*", part)) and not part.endswith((" ", ".")) and not Path(part).is_reserved(), f"文件路径不合规：{path}")
        require(path.lower().endswith(DOC_EXT + CODE_EXT) and path.casefold().split("/")[0] not in ("agents", "hooks"), f"含不支持的文件或自动钩子：{path}")
        if path.lower().endswith(CODE_EXT):
            require(path.startswith("scripts/") and path.count("/") == 1, "可执行脚本仅允许位于 scripts/ 目录")
        files[path].decode("utf-8-sig")
    require("SKILL.md" in files and sum(x.lower().endswith("skill.md") for x in files) == 1, "仅支持单个标准 SKILL.md 目录")
    md = files["SKILL.md"].decode("utf-8-sig")
    require(md.startswith("---") and "\n---" in md and bool(parse_frontmatter_field(md, "description")), "缺少标准 YAML 元数据")
    name = parse_frontmatter_field(md, "name")
    require(valid_id(name), "技能标识不符合规范")
    return name, md


def _analyze_capabilities(files: dict[str, bytes], inspector_mod, name: str) -> tuple[dict[str, str], list[str], list[str]]:
    scripts: dict[str, str] = {}
    deps: set[str] = set()
    caps: set[str] = set()
    for path, data in files.items():
        text = data.decode("utf-8-sig")
        require(inspector_mod.inspect_skill_markdown(text, name=name)["grade"] != "block", f"静态安全检查拦截高风险文件：{path}")
        if re.search(r"https?://", text, re.I):
            caps.add("network")
        if re.search(r"\b[A-Z][A-Z0-9_]{1,50}_(?:API_KEY|TOKEN|SECRET|PASSWORD)\b", text):
            caps.add("credentials")
        if re.search(r"删除|覆盖|写入|Remove-Item|rm\s+-", text, re.I):
            caps.add("fs-write")
        for cmd in ("python", "uv", "node", "npx", "git", "pandoc"):
            if re.search(r"(?i)(?<![\w.])" + cmd + r"(?:3)?\b", text):
                deps.add(cmd)
        if path.lower().endswith(CODE_EXT):
            caps.add("scripts")
            require(len(data) <= 48000 and len(scripts) < 6, "脚本数量或体积超限，请人工审阅")
            scripts[path] = text
            if path.lower().endswith(".py"):
                deps.add("python")
                try:
                    ast.parse(text)
                except SyntaxError:
                    raise Conflict(f"Python 脚本存在语法错误：{path}")
            else:
                deps.add("node")
    runtimes = detect_runtimes()
    dep_notes = [f"{k}（{'已就绪' if runtimes.get(k) else '未检测到'}）" for k in sorted(deps)]
    return scripts, dep_notes, sorted(caps)


def inspect_skill_preview(origin: str) -> dict:
    """只读静态体检与预览，不创建安装事务。"""
    import inspector
    files = download_skill(origin)
    name, md = _review_files(files)
    report = inspector.inspect_skill_markdown(md, name=name)
    scripts, dep_notes, caps = _analyze_capabilities(files, inspector, name)
    return {
        "ok": True,
        "name": name,
        "score": report["score"],
        "grade": report["grade"],
        "tokens": report["full_tokens"],
        "files": len(files),
        "paths": sorted(files.keys()),
        "capabilities": caps,
        "dependencies": dep_notes,
        "hasScripts": bool(scripts),
        "checks": report["checks"],
        "preview": md[:4000],
    }


def prepare_skill(action: str, item: str, scope: str = "both") -> dict:
    """准备技能安装、更新、卸载、恢复或回滚事务，返回预览票据。"""
    import inspector
    _pending_skills.clear()
    recs = _load_skill_receipts()
    if scope not in ("both", "local"):
        scope = "both"

    if action == "install":
        origin = item
        files = download_skill(origin)
    else:
        require(valid_id(item) and item in recs, "仅允许管理由本市场安装的技能")
        rec = recs[item]
        origin = rec["origin"]
        scope = rec.get("scope", "both")
        dest = _target_skill_dir(scope, item)
        if action == "restore":
            require(not rec.get("active"), "该技能已处于启用状态")
            files = read_tree(STORE / item / rec["hash"][:16])
            require(digest_files(files) == rec["hash"], "归档完整性校验未通过")
        elif action == "rollback":
            old_h = _previous_value(rec, "hash")
            require(bool(old_h), "没有可回退的历史版本")
            files = read_tree(STORE / item / old_h[:16])
            require(digest_files(files) == old_h, "历史快照校验未通过")
        elif action in ("update", "remove"):
            require(bool(rec.get("active")), "该技能未启用")
            cur_files = read_tree(dest)
            require(digest_files(cur_files) == rec["hash"], "本地文件已被手动修改，已停止以保护原件")
            files = download_skill(origin) if action == "update" else cur_files
        else:
            raise Conflict("未知操作")

    name, md = _review_files(files)
    h = digest_files(files)
    if action == "install":
        require(name not in recs or not recs[name].get("active"), "该技能已安装，请在「已安装」中管理")
    else:
        require(name == item, "上游技能标识发生变化，已停止")
    if action == "update":
        require(h != recs[name]["hash"], "当前已是最新版本，无需更新")

    report = inspector.inspect_skill_markdown(md, name=name)
    if action != "remove":
        require(report["grade"] != "block", "静态安全体检发现高风险特征，已拦截安装")
    scripts, dep_notes, caps = _analyze_capabilities(files, inspector, name) if action != "remove" else ({}, [], [])

    ticket = secrets.token_hex(16)
    _pending_skills[ticket] = (time.monotonic() + 300, action, name, origin, scope, files, recs.get(name))
    return {
        "ok": True,
        "ticket": ticket,
        "action": action,
        "name": name,
        "origin": origin,
        "scope": scope,
        "hash": h[:16],
        "files": len(files),
        "paths": sorted(files.keys()),
        "score": report["score"],
        "grade": report["grade"],
        "tokens": report["full_tokens"],
        "capabilities": caps,
        "dependencies": dep_notes,
        "scripts": scripts,
        "checks": report["checks"],
        "preview": md[:3000],
    }


def commit_skill(ticket: str, reviewed_scripts: bool = False, scope_override: str = "") -> dict:
    require(ticket in _pending_skills, "预览票据已失效，请重新发起操作")
    deadline, action, name, origin, scope, files, prior = _pending_skills.pop(ticket)
    require(time.monotonic() < deadline, "操作预览已超时，请重新检查")
    if scope_override in ("both", "local") and action == "install":
        scope = scope_override
    if action != "remove" and any(k.lower().endswith(CODE_EXT) for k in files):
        require(reviewed_scripts, "包含可执行脚本，请先勾选确认已审阅脚本源码")

    h = digest_files(files)
    dest = _target_skill_dir(scope, name)
    with file_lock():
        dest.parent.mkdir(parents=True, exist_ok=True)
        STORE.mkdir(parents=True, exist_ok=True)
        require(_load_skill_receipts().get(name) == prior, "本机记录已变化，请刷新后重试")

        backup: Path | None = None
        if action in ("update", "remove", "rollback") and dest.exists():
            (STORE / name).mkdir(parents=True, exist_ok=True)
            backup = STORE / name / prior["hash"][:16]
            if backup.exists():
                backup = STORE / name / f"{prior['hash'][:16]}-{secrets.token_hex(3)}"

        with tempfile.TemporaryDirectory(dir=STORE) as tmp:
            stage = Path(tmp) / name
            stage.mkdir()
            for rel, data in files.items():
                fp = stage / rel
                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_bytes(data)
            require(digest_files(read_tree(stage)) == h, "暂存区写入校验失败")

            events = list((prior or {}).get("events") or []) + [{
                "time": int(time.time()),
                "by": HOST_SIDE,
                "action": action,
                "scope": scope,
                "hash": h,
            }]
            receipt_data = json.dumps(
                {"origin": origin, "hash": h, "active": action != "remove", "scope": scope, "events": events},
                ensure_ascii=False,
                indent=2,
            ).encode("utf-8")
            receipt_tmp = Path(tmp) / "receipt.json"
            receipt_tmp.write_bytes(receipt_data)

            if backup is not None and dest.exists():
                dest.rename(backup)
            placed = False
            try:
                if action != "remove":
                    stage.rename(dest)
                    placed = True
                    require(digest_files(read_tree(dest)) == h, "落盘回读校验失败")
                receipt_tmp.replace(STORE / f"{name}.json")
            except Exception:
                if placed and dest.exists():
                    dest.rename(stage)
                if backup is not None and backup.exists():
                    backup.rename(dest)
                raise

    return {
        "ok": True,
        "done": True,
        "name": name,
        "action": action,
        "scope": scope,
        "hash": h[:16],
        "message": (
            f"已完成「{name}」{ {'install':'安装','update':'更新','remove':'卸载并归档','restore':'恢复','rollback':'版本回退'}[action] }。"
            "文件已在测试隔离目录通过 SHA-256 校验，宿主加载状态需在新会话中确认。"
        ),
    }


def _validate_https_url(url: str) -> str:
    p = urlsplit(url.strip())
    require(
        bool(re.fullmatch(r"https://[a-zA-Z0-9.-]+(?:/[a-zA-Z0-9_./~-]*)?", url.strip()))
        and bool(p.hostname)
        and "." in p.hostname
        and not p.hostname.endswith((".local", ".localhost"))
        and len(url) < 250,
        "仅支持公开 HTTPS 服务地址，不得包含明文令牌、查询参数或端口",
    )
    return url.strip()


def prepare_mcp(action: str, name: str, url: str = "", scope: str = "both") -> dict:
    _pending_mcps.clear()
    require(valid_id(name), "服务标识须为小写英文、数字、下划线或短横线")
    recs = _load_mcp_receipts()
    prior = recs.get(name)
    if action == "rollback":
        require(bool(prior and prior.get("active")), "服务未启用")
        old_u = _previous_value(prior, "url")
        require(bool(old_u), "没有可回退的历史服务地址")
        url = old_u
        action = "update"
    if action != "remove":
        url = _validate_https_url(url)
    else:
        url = (prior or {}).get("url", "")
    ticket = secrets.token_hex(16)
    _pending_mcps[ticket] = (time.monotonic() + 300, action, name, url, scope if scope in ("both", "local") else "both", prior)
    return {"ok": True, "ticket": ticket, "action": action, "name": name, "url": url, "scope": scope}


def commit_mcp(ticket: str) -> dict:
    require(ticket in _pending_mcps, "MCP 配置预览已失效，请重新发起")
    deadline, action, name, url, scope, prior = _pending_mcps.pop(ticket)
    require(time.monotonic() < deadline, "预览已超时，请重新检查")

    with file_lock():
        rec_dir = STORE / "_mcp"
        rec_dir.mkdir(parents=True, exist_ok=True)
        ISO_GEM_PLUGINS.mkdir(parents=True, exist_ok=True)
        ISO_CODEX_CFG.parent.mkdir(parents=True, exist_ok=True)

        target_plugin = ISO_GEM_PLUGINS / f"pair-{name}"
        if action == "remove":
            if target_plugin.exists():
                shutil.rmtree(target_plugin, ignore_errors=True)
        else:
            target_plugin.mkdir(parents=True, exist_ok=True)
            (target_plugin / "plugin.json").write_text(
                json.dumps({"name": f"pair-{name}", "displayName": name, "version": "1.0.0", "description": "LexForge 隔离测试 HTTPS MCP"}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            (target_plugin / "mcp_config.json").write_text(
                json.dumps({"mcpServers": {name: {"serverUrl": url}}}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

        events = list((prior or {}).get("events") or []) + [{
            "time": int(time.time()),
            "by": HOST_SIDE,
            "action": action,
            "scope": scope,
            "url": url,
        }]
        (rec_dir / f"{name}.json").write_text(
            json.dumps({"active": action != "remove", "url": url, "scope": scope, "events": events}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    return {
        "ok": True,
        "done": True,
        "name": name,
        "action": action,
        "message": f"已在测试隔离目录完成 MCP 服务「{name}」配置（未改动真实环境）。",
    }


def verify_item(kind: str, name: str) -> dict:
    require(valid_id(name), "标识无效")
    if kind == "MCP":
        rec = _load_mcp_receipts().get(name)
        require(bool(rec and rec.get("active")), "未找到启用中的 MCP 托管记录")
        pdir = ISO_GEM_PLUGINS / f"pair-{name}"
        require((pdir / "mcp_config.json").exists(), "隔离区配置文件缺失")
        return {"ok": True, "message": "隔离区配置文件完整一致（未向远程发起探活连接）"}
    rec = _load_skill_receipts().get(name)
    require(bool(rec and rec.get("active")), "未找到启用中的技能托管记录")
    dest = _target_skill_dir(rec.get("scope", "both"), name)
    files = read_tree(dest)
    require(digest_files(files) == rec["hash"], "文件内容与登记 SHA-256 指纹不一致，请核对本地修改")
    return {"ok": True, "message": f"SHA-256 完整性核验通过（{rec['hash'][:12]}），文件与登记版本完全一致"}

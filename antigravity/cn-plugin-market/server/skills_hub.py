"""Agent Skills 技能市场后端模块（腾讯 SkillHub + SkillsMP + Skills.sh + GitHub 完整技能包安装）。

安装的技能写入标准全局目录 `~/.gemini/config/skills/<skill-dir>/`，
Antigravity 会自动发现并在下一轮生效，且会自动同步至「快捷指令台」，软件更新不会清除。
"""

from __future__ import annotations

import asyncio
import io
import json
import re
import shutil
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlparse

import httpx

SERVER_DIR = Path(__file__).resolve().parent
CURATED_SKILLS_PATH = SERVER_DIR / "curated_skills.json"
SKILLS_ROOT = Path.home() / ".gemini" / "config" / "skills"

SKILLSMP_BASE = "https://skillsmp.com/api/v1"
SKILLS_SH_BASE = "https://skills.sh/api"
SKILLHUB_BASE = "https://api.skillhub.cn/api"

HTTP_HEADERS = {
    "User-Agent": "Antigravity-CN-Plugin-Market/1.3",
    "Accept": "application/json, text/plain, */*",
}

MAX_ZIP_BYTES = 10 * 1024 * 1024     # 超过 10 MiB 的超大仓库走 raw 精准拉取避免卡顿
MAX_SKILL_FILES = 80                 # 单个技能最多提取文件数
MAX_SKILL_TOTAL_BYTES = 10 * 1024 * 1024

_curated_skills_cache: dict[str, Any] = {"mtime": 0.0, "items": None}
_installed_skills_cache: dict[str, Any] = {"ts": 0.0, "items": None}
_skill_search_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_skillhub_zip_cache: dict[str, tuple[float, bytes]] = {}
_shared_client: httpx.AsyncClient | None = None


def _get_http_client() -> httpx.AsyncClient:
    """复用长连接 HTTP 客户端池，避免反复 DNS/TCP/TLS 握手。"""
    global _shared_client
    if _shared_client is None or _shared_client.is_closed:
        _shared_client = httpx.AsyncClient(
            timeout=httpx.Timeout(18.0, connect=6.0),
            headers=HTTP_HEADERS,
            follow_redirects=True,
            limits=httpx.Limits(max_keepalive_connections=12, max_connections=24),
        )
    return _shared_client


def _cache_get(key: str, ttl: float = 120.0) -> dict[str, Any] | None:
    hit = _skill_search_cache.get(key)
    if hit and (time.monotonic() - hit[0]) < ttl:
        return hit[1]
    return None


def _cache_set(key: str, val: dict[str, Any]) -> None:
    if len(_skill_search_cache) >= 48:
        oldest = min(_skill_search_cache.items(), key=lambda kv: kv[1][0])[0]
        _skill_search_cache.pop(oldest, None)
    _skill_search_cache[key] = (time.monotonic(), val)


# ---------------------------------------------------------------------------
# 基础解析与本地技能扫描
# ---------------------------------------------------------------------------


def parse_frontmatter(md_text: str) -> dict[str, str]:
    """轻量解析 SKILL.md 顶部的 YAML frontmatter。"""
    m = re.match(r"^\s*---\s*\r?\n([\s\S]*?)\r?\n---\s*(?:\r?\n|$)", md_text or "")
    if not m:
        return {}
    block = m.group(1)
    result: dict[str, str] = {}
    lines = block.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        km = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", line)
        if not km:
            i += 1
            continue
        key = km.group(1).strip()
        val = km.group(2).strip()
        if val in (">", ">-", "|", "|-"):
            buf = []
            i += 1
            while i < len(lines) and (lines[i].startswith(" ") or lines[i].startswith("\t") or lines[i].strip() == ""):
                buf.append(lines[i].strip())
                i += 1
            result[key] = " ".join(p for p in buf if p).strip()
            continue
        if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
            val = val[1:-1]
        result[key] = val
        i += 1
    return result


def slugify_skill_dir(raw: str) -> str:
    text = (raw or "").strip().lower()
    text = text.replace("@", "").replace("/", "-").replace("_", "-")
    text = re.sub(r"[^a-z0-9-]+", "-", text)
    text = re.sub(r"-{2,}", "-", text).strip("-")
    return text[:48].rstrip("-") or "custom-skill"


def load_curated_skills() -> list[dict[str, Any]]:
    if not CURATED_SKILLS_PATH.exists():
        return []
    try:
        mt = CURATED_SKILLS_PATH.stat().st_mtime
        if _curated_skills_cache["items"] is not None and _curated_skills_cache["mtime"] == mt:
            return [dict(x) for x in _curated_skills_cache["items"]]
        items = json.loads(CURATED_SKILLS_PATH.read_text(encoding="utf-8"))
        _curated_skills_cache["mtime"] = mt
        _curated_skills_cache["items"] = items
        return [dict(x) for x in items]
    except Exception:
        return []


def scan_installed_skills(force: bool = False) -> list[dict[str, Any]]:
    """扫描 ~/.gemini/config/skills/ 下全部已安装的个人全局技能（带 15 秒短缓存，安装卸载即时失效）。"""
    now = time.monotonic()
    if not force and _installed_skills_cache["items"] is not None and (now - _installed_skills_cache["ts"]) < 15.0:
        return [dict(x) for x in _installed_skills_cache["items"]]
    if not SKILLS_ROOT.exists():
        _installed_skills_cache["ts"] = now
        _installed_skills_cache["items"] = []
        return []
    items: list[dict[str, Any]] = []
    for entry in sorted(SKILLS_ROOT.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_dir():
            continue
        sm = entry / "SKILL.md"
        if not sm.exists():
            continue
        try:
            text = sm.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            text = ""
        fm = parse_frontmatter(text)
        meta_path = entry / ".cn_skill_meta.json"
        meta: dict[str, Any] = {}
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                meta = {}

        file_count = sum(1 for p in entry.rglob("*") if p.is_file() and p.name != ".cn_skill_meta.json")
        items.append(
            {
                "dir": entry.name,
                "path": str(entry),
                "name": fm.get("name") or meta.get("display_name") or entry.name,
                "display_name": meta.get("display_name") or fm.get("name") or entry.name,
                "description": fm.get("description") or meta.get("description") or "",
                "source": meta.get("source") or "manual",
                "source_id": meta.get("source_id") or "",
                "github_url": meta.get("github_url") or "",
                "installed_at": meta.get("installed_at") or "",
                "file_count": file_count,
                "managed_by_market": bool(meta.get("managed_by_market")),
            }
        )
    _installed_skills_cache["ts"] = time.monotonic()
    _installed_skills_cache["items"] = items
    return [dict(x) for x in items]


def installed_skill_map(installed: list[dict[str, Any]]) -> dict[str, str]:
    m: dict[str, str] = {}
    for s in installed:
        if s.get("source_id"):
            m[s["source_id"]] = s["dir"]
        if s.get("github_url"):
            m[s["github_url"].rstrip("/")] = s["dir"]
        m[s["dir"]] = s["dir"]
        if s.get("name"):
            m[s["name"]] = s["dir"]
    return m


# ---------------------------------------------------------------------------
# GitHub URL 解析与 SKILL.md 定位
# ---------------------------------------------------------------------------


def parse_github_url(url: str) -> dict[str, str]:
    """解析 GitHub 网页 URL 或 raw.githubusercontent.com URL，提取 repo / branch / subpath。"""
    raw = (url or "").strip()
    if not raw:
        return {"repo": "", "branch": "", "subpath": "", "raw_direct_url": ""}

    # 支持直接输入 owner/repo 或 owner/repo/skill
    if not raw.startswith("http://") and not raw.startswith("https://"):
        parts = [p for p in raw.strip("/").split("/") if p]
        if len(parts) == 2:
            return {"repo": f"{parts[0]}/{parts[1]}", "branch": "", "subpath": "", "raw_direct_url": ""}
        if len(parts) > 2:
            return {"repo": f"{parts[0]}/{parts[1]}", "branch": "", "subpath": "/".join(parts[2:]), "raw_direct_url": ""}
        return {"repo": "", "branch": "", "subpath": "", "raw_direct_url": ""}

    parsed = urlparse(raw)
    host = (parsed.netloc or "").lower()
    segs = [unquote(s) for s in parsed.path.strip("/").split("/") if s]

    if host == "raw.githubusercontent.com" and len(segs) >= 4:
        repo = f"{segs[0]}/{segs[1]}"
        branch = segs[2]
        rest = segs[3:]
        if rest and rest[-1].lower() == "skill.md":
            rest = rest[:-1]
        return {"repo": repo, "branch": branch, "subpath": "/".join(rest), "raw_direct_url": raw}

    if host in ("github.com", "www.github.com") and len(segs) >= 2:
        repo = f"{segs[0]}/{segs[1]}".removesuffix(".git")
        if len(segs) >= 4 and segs[2] in ("tree", "blob"):
            branch = segs[3]
            rest = segs[4:]
            if rest and rest[-1].lower() == "skill.md":
                rest = rest[:-1]
            return {"repo": repo, "branch": branch, "subpath": "/".join(rest), "raw_direct_url": ""}
        return {"repo": repo, "branch": "", "subpath": "", "raw_direct_url": ""}

    # 其他直接指向 SKILL.md 的 HTTPS 链接
    return {"repo": "", "branch": "", "subpath": "", "raw_direct_url": raw}


def _raw_url(repo: str, branch: str, path_in_repo: str) -> str:
    clean = path_in_repo.strip("/")
    encoded_path = "/".join(quote(seg, safe="") for seg in clean.split("/") if seg)
    return f"https://raw.githubusercontent.com/{repo}/{branch}/{encoded_path}"


async def _fetch_raw_skill_md(
    client: httpx.AsyncClient,
    repo: str,
    branch: str,
    subpath: str,
) -> tuple[str, str, str] | None:
    """尝试从 raw.githubusercontent.com 拉取 SKILL.md，返回 (branch, subpath, md_text)。"""
    branches = [branch] if branch else ["main", "master"]
    rel = f"{subpath.strip('/')}/SKILL.md" if subpath.strip("/") else "SKILL.md"
    for br in branches:
        url = _raw_url(repo, br, rel)
        try:
            r = await client.get(url, follow_redirects=True)
            if r.status_code == 200 and r.text.strip():
                return (br, subpath.strip("/"), r.text)
        except Exception:
            continue
    return None


async def _stream_zip_with_limit(client: httpx.AsyncClient, repo: str, branch: str) -> bytes | None:
    """流式下载 codeload zipball，超出 MAX_ZIP_BYTES 立即中止避免超大仓卡顿。"""
    url = f"https://codeload.github.com/{repo}/zip/{branch or 'HEAD'}"
    try:
        async with client.stream("GET", url, follow_redirects=True) as resp:
            if resp.status_code != 200:
                return None
            cl = resp.headers.get("content-length")
            if cl and cl.isdigit() and int(cl) > MAX_ZIP_BYTES:
                return None
            buf = bytearray()
            async for chunk in resp.aiter_bytes(chunk_size=65536):
                buf.extend(chunk)
                if len(buf) > MAX_ZIP_BYTES:
                    return None
            return bytes(buf)
    except Exception:
        return None


async def _fetch_skillhub_zip(client: httpx.AsyncClient, slug: str) -> bytes | None:
    """下载腾讯 SkillHub 技能 ZIP 包（带 90 秒内存缓存与体积限制）。"""
    clean_slug = (slug or "").strip()
    if not clean_slug:
        return None
    hit = _skillhub_zip_cache.get(clean_slug)
    if hit and (time.monotonic() - hit[0]) < 90.0:
        return hit[1]
    url = f"{SKILLHUB_BASE}/v1/download?slug={quote(clean_slug, safe='')}"
    try:
        async with client.stream("GET", url, follow_redirects=True) as resp:
            if resp.status_code != 200:
                return None
            cl = resp.headers.get("content-length")
            if cl and cl.isdigit() and int(cl) > MAX_ZIP_BYTES:
                return None
            buf = bytearray()
            async for chunk in resp.aiter_bytes(chunk_size=65536):
                buf.extend(chunk)
                if len(buf) > MAX_ZIP_BYTES:
                    return None
            data = bytes(buf)
            if len(_skillhub_zip_cache) >= 16:
                oldest = min(_skillhub_zip_cache.items(), key=lambda kv: kv[1][0])[0]
                _skillhub_zip_cache.pop(oldest, None)
            _skillhub_zip_cache[clean_slug] = (time.monotonic(), data)
            return data
    except Exception:
        return None


def _extract_skill_md_from_zip(zip_bytes: bytes) -> tuple[str, str] | None:
    """从通用技能 ZIP 包中定位 SKILL.md，返回 (根目录前缀, md_text)。"""
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            candidates: list[tuple[int, str, zipfile.ZipInfo]] = []
            for info in zf.infolist():
                if info.is_dir():
                    continue
                norm = info.filename.replace("\\", "/").lstrip("/")
                parts = [p for p in norm.split("/") if p]
                if not parts:
                    continue
                if parts[-1].lower() == "skill.md":
                    prefix = "/".join(parts[:-1])
                    candidates.append((len(parts), prefix, info))
            if not candidates:
                return None
            candidates.sort(key=lambda x: x[0])
            _, prefix, info = candidates[0]
            md = zf.read(info).decode("utf-8", errors="ignore")
            return (prefix, md)
    except Exception:
        return None


def _is_skillhub_target(source: str, github_url: str) -> bool:
    if (source or "").strip().lower() == "skillhub":
        return True
    u = (github_url or "").strip().lower()
    return "skillhub.cn/" in u


async def locate_skill_markdown(
    repo: str = "",
    branch: str = "",
    subpath: str = "",
    github_url: str = "",
    skill_slug: str = "",
    source: str = "",
) -> dict[str, Any]:
    """智能定位并读取远程 SKILL.md，支持腾讯 SkillHub、精确路径、常见目录猜测与轻量 zipball 自动扫描。"""
    client = _get_http_client()

    # 情况 0：腾讯 SkillHub（国内直连 ZIP 包，免 GitHub）
    if _is_skillhub_target(source, github_url):
        slug = (skill_slug or "").strip()
        if not slug and github_url:
            segs = [s for s in urlparse(github_url).path.strip("/").split("/") if s]
            if segs:
                slug = segs[-1]
        if not slug:
            return {"ok": False, "error": "缺少腾讯 SkillHub 技能标识（slug）。"}
        zip_bytes = await _fetch_skillhub_zip(client, slug)
        if not zip_bytes:
            return {"ok": False, "error": f"未能从腾讯 SkillHub 下载技能包（{slug}），请检查网络或稍后重试。"}
        found = _extract_skill_md_from_zip(zip_bytes)
        if not found:
            return {"ok": False, "error": f"腾讯 SkillHub 技能包（{slug}）中未找到 SKILL.md。"}
        _, md = found
        fm = parse_frontmatter(md)
        s_name = fm.get("name") or slug
        page_url = github_url or f"https://skillhub.cn/skills/{slug}"
        return {
            "ok": True,
            "source": "skillhub",
            "repo": "",
            "branch": "",
            "subpath": "",
            "raw_url": f"{SKILLHUB_BASE}/v1/download?slug={quote(slug, safe='')}",
            "github_url": page_url,
            "name": s_name,
            "description": fm.get("description") or "",
            "suggested_dir": slugify_skill_dir(slug),
            "markdown": md,
        }

    parsed = parse_github_url(github_url)
    repo = (repo or parsed["repo"]).strip()
    branch = (branch or parsed["branch"]).strip()
    subpath = (subpath if subpath != "" else parsed["subpath"]).strip("/")
    raw_direct = parsed["raw_direct_url"]
    # 情况 1：非 GitHub 的直链 SKILL.md
    if not repo and raw_direct:
        r = await client.get(raw_direct)
        r.raise_for_status()
        md = r.text
        fm = parse_frontmatter(md)
        return {
            "ok": True,
            "repo": "",
            "branch": "",
            "subpath": "",
            "raw_url": raw_direct,
            "github_url": raw_direct,
            "name": fm.get("name") or skill_slug or "custom-skill",
            "description": fm.get("description") or "",
            "suggested_dir": slugify_skill_dir(fm.get("name") or skill_slug or "custom-skill"),
            "markdown": md,
        }

    if not repo or "/" not in repo:
        return {"ok": False, "error": "缺少有效的 GitHub 仓库路径（如 owner/repo）或 SKILL.md 链接。"}

    # 情况 2：已有明确 subpath 或根目录直测
    if subpath or not skill_slug:
        hit = await _fetch_raw_skill_md(client, repo, branch, subpath)
        if hit:
            br, sp, md = hit
            fm = parse_frontmatter(md)
            s_name = fm.get("name") or (sp.split("/")[-1] if sp else repo.split("/")[-1])
            return {
                "ok": True,
                "repo": repo,
                "branch": br,
                "subpath": sp,
                "raw_url": _raw_url(repo, br, f"{sp}/SKILL.md" if sp else "SKILL.md"),
                "github_url": f"https://github.com/{repo}/tree/{br}/{sp}" if sp else f"https://github.com/{repo}",
                "name": s_name,
                "description": fm.get("description") or "",
                "suggested_dir": slugify_skill_dir(s_name),
                "markdown": md,
            }

    # 情况 3：来自 skills.sh（有 repo + skill_slug），并发探测常见标准目录
    slug = (skill_slug or "").strip()
    if slug:
        candidates = [
            f"skills/{slug}",
            slug,
            f".agents/skills/{slug}",
            f".claude/skills/{slug}",
            f"plugins/{slug}",
            f"legal/skills/{slug}",
            f"plugins/legal/skills/{slug}",
            "",
        ]
        target_branch = branch or "main"
        tasks = [_fetch_raw_skill_md(client, repo, target_branch, cand) for cand in candidates]
        results = await asyncio.gather(*tasks)
        root_fallback: tuple[str, str, str, dict[str, str]] | None = None
        for hit in results:
            if not hit:
                continue
            br, sp, md = hit
            fm = parse_frontmatter(md)
            fm_name = (fm.get("name") or "").strip().lower()
            # 根目录命中但名称与目标 slug 不一致时暂存兜底，优先检查后续或 zipball 中的精确匹配
            if sp == "" and fm_name and fm_name != slug.lower():
                root_fallback = (br, sp, md, fm)
                continue
            s_name = fm.get("name") or slug
            return {
                "ok": True,
                "repo": repo,
                "branch": br,
                "subpath": sp,
                "raw_url": _raw_url(repo, br, f"{sp}/SKILL.md" if sp else "SKILL.md"),
                "github_url": f"https://github.com/{repo}/tree/{br}/{sp}" if sp else f"https://github.com/{repo}",
                "name": s_name,
                "description": fm.get("description") or "",
                "suggested_dir": slugify_skill_dir(s_name),
                "markdown": md,
            }

        # 情况 4：若标准目录未精确命中（例如嵌套在 plugins/<pkg>/skills/<slug>/），下载轻量 zipball 扫描定位
        zip_bytes = await _stream_zip_with_limit(client, repo, branch or "HEAD")
        if zip_bytes:
            with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
                fallback_hit = None
                for info in zf.infolist():
                    if info.is_dir() or not info.filename.endswith("/SKILL.md"):
                        continue
                    parts = info.filename.split("/")
                    inner = "/".join(parts[1:-1])
                    dir_base = parts[-2] if len(parts) >= 2 else ""
                    try:
                        md = zf.read(info).decode("utf-8", errors="ignore")
                    except Exception:
                        continue
                    fm = parse_frontmatter(md)
                    fm_name = (fm.get("name") or "").strip().lower()
                    if dir_base.lower() == slug.lower() or fm_name == slug.lower():
                        br = branch or "main"
                        s_name = fm.get("name") or slug
                        return {
                            "ok": True,
                            "repo": repo,
                            "branch": br,
                            "subpath": inner,
                            "raw_url": _raw_url(repo, br, f"{inner}/SKILL.md" if inner else "SKILL.md"),
                            "github_url": f"https://github.com/{repo}/tree/{br}/{inner}" if inner else f"https://github.com/{repo}",
                            "name": s_name,
                            "description": fm.get("description") or "",
                            "suggested_dir": slugify_skill_dir(s_name),
                            "markdown": md,
                        }
                    if fallback_hit is None:
                        fallback_hit = (inner, md, fm)

                if fallback_hit:
                    inner, md, fm = fallback_hit
                    br = branch or "main"
                    s_name = fm.get("name") or slug
                    return {
                        "ok": True,
                        "repo": repo,
                        "branch": br,
                        "subpath": inner,
                        "raw_url": _raw_url(repo, br, f"{inner}/SKILL.md" if inner else "SKILL.md"),
                        "github_url": f"https://github.com/{repo}/tree/{br}/{inner}" if inner else f"https://github.com/{repo}",
                        "name": s_name,
                        "description": fm.get("description") or "",
                        "suggested_dir": slugify_skill_dir(s_name),
                        "markdown": md,
                    }

        if root_fallback:
            br, sp, md, fm = root_fallback
            s_name = fm.get("name") or slug
            return {
                "ok": True,
                "repo": repo,
                "branch": br,
                "subpath": sp,
                "raw_url": _raw_url(repo, br, "SKILL.md"),
                "github_url": f"https://github.com/{repo}",
                "name": s_name,
                "description": fm.get("description") or "",
                "suggested_dir": slugify_skill_dir(s_name),
                "markdown": md,
            }

    return {"ok": False, "error": f"未能在仓库 {repo} 中找到对应的 SKILL.md，请点击原主页确认具体子目录链接后使用「粘贴 GitHub 链接安装」。"}


# ---------------------------------------------------------------------------
# 双引擎在线搜索：SkillsMP + Skills.sh
# ---------------------------------------------------------------------------


async def search_skillsmp(query: str = "", page: int = 1, limit: int = 18) -> dict[str, Any]:
    q = (query or "").strip() or "法律"
    pg = max(1, int(page))
    lim = max(1, min(30, int(limit)))
    cache_key = f"skillsmp|{q.lower()}|{pg}|{lim}"
    cached = _cache_get(cache_key)
    if cached is not None:
        inst_map = installed_skill_map(scan_installed_skills())
        out = dict(cached)
        out["items"] = [
            {
                **it,
                "installed_dir": inst_map.get(it["id"]) or inst_map.get(it["github_url"].rstrip("/")) or inst_map.get(it["skill_dir"], ""),
            }
            for it in cached["items"]
        ]
        out["cached"] = True
        return out

    params = {"q": q, "limit": lim, "page": pg}
    try:
        client = _get_http_client()
        r = await client.get(f"{SKILLSMP_BASE}/skills/search", params=params)
        r.raise_for_status()
        body = r.json()
    except Exception as exc:
        return {"ok": False, "error": f"连接 SkillsMP 失败：{exc}", "items": []}

    raw_skills = (body.get("data") or {}).get("skills") or []
    pagination = (body.get("data") or {}).get("pagination") or {}
    inst_map = installed_skill_map(scan_installed_skills())

    items = []
    for s in raw_skills:
        gurl = str(s.get("githubUrl") or "")
        parsed = parse_github_url(gurl)
        name = str(s.get("name") or "")
        sid = str(s.get("id") or f"{parsed['repo']}/{name}")
        items.append(
            {
                "id": sid,
                "source": "skillsmp",
                "name": name,
                "skill_dir": slugify_skill_dir(name),
                "author": str(s.get("author") or ""),
                "description": str(s.get("description") or "")[:220],
                "stars": s.get("stars"),
                "installs": 0,
                "language": str(s.get("contentLanguage") or ""),
                "github_url": gurl,
                "skill_url": str(s.get("skillUrl") or gurl),
                "repo": parsed["repo"],
                "branch": parsed["branch"],
                "subpath": parsed["subpath"],
                "skill_slug": name,
                "installed_dir": inst_map.get(sid) or inst_map.get(gurl.rstrip("/")) or inst_map.get(slugify_skill_dir(name), ""),
            }
        )

    total = int(pagination.get("total") or len(items))
    has_more = bool(pagination.get("hasNext")) or ((pg * lim) < total)
    res = {
        "ok": True,
        "source": "skillsmp",
        "query": q,
        "page": pg,
        "total": total,
        "has_more": has_more,
        "items": items,
    }
    _cache_set(cache_key, res)
    return res


async def search_skills_sh(query: str = "", limit: int = 18) -> dict[str, Any]:
    q = (query or "").strip()
    if len(q) < 2:
        q = "docx"
    lim = max(1, min(30, int(limit)))
    cache_key = f"skills_sh|{q.lower()}|{lim}"
    cached = _cache_get(cache_key)
    if cached is not None:
        inst_map = installed_skill_map(scan_installed_skills())
        out = dict(cached)
        out["items"] = [
            {**it, "installed_dir": inst_map.get(it["id"]) or inst_map.get(it["skill_dir"], "")}
            for it in cached["items"]
        ]
        out["cached"] = True
        return out

    params = {"q": q, "limit": lim}
    try:
        client = _get_http_client()
        r = await client.get(f"{SKILLS_SH_BASE}/search", params=params)
        r.raise_for_status()
        body = r.json()
    except Exception as exc:
        return {"ok": False, "error": f"连接 Skills.sh 失败：{exc}", "items": []}

    raw_skills = body.get("skills") or []
    inst_map = installed_skill_map(scan_installed_skills())

    items = []
    for s in raw_skills:
        sid = str(s.get("id") or "")
        src = str(s.get("source") or "")
        slug = str(s.get("skillId") or s.get("name") or "")
        is_gh = "/" in src and "." not in src.split("/")[0]
        gurl = f"https://github.com/{src}" if is_gh else f"https://skills.sh/{sid}"
        items.append(
            {
                "id": sid,
                "source": "skills_sh",
                "name": str(s.get("name") or slug),
                "skill_dir": slugify_skill_dir(slug),
                "author": src.split("/")[0] if "/" in src else src,
                "description": f"来自 {src}（Skills.sh 热门技能，点击「🛡️ 体检/预览」实时读取完整说明）",
                "stars": 0,
                "installs": s.get("installs"),
                "github_url": gurl,
                "skill_url": f"https://skills.sh/{sid}",
                "repo": src if is_gh else "",
                "branch": "",
                "subpath": "",
                "skill_slug": slug,
                "installed_dir": inst_map.get(sid) or inst_map.get(slugify_skill_dir(slug), ""),
            }
        )

    res = {
        "ok": True,
        "source": "skills_sh",
        "query": q,
        "page": 1,
        "total": len(items),
        "has_more": False,
        "items": items,
    }
    _cache_set(cache_key, res)
    return res


async def search_skillhub(query: str = "", page: int = 1, limit: int = 18) -> dict[str, Any]:
    """实时搜索腾讯 SkillHub（skillhub.cn）开放技能市场（免鉴权、国内直连）。"""
    q = (query or "").strip()
    pg = max(1, int(page))
    lim = max(1, min(30, int(limit)))
    cache_key = f"skillhub|{q.lower()}|{pg}|{lim}"
    cached = _cache_get(cache_key)
    if cached is not None:
        inst_map = installed_skill_map(scan_installed_skills())
        out = dict(cached)
        out["items"] = [
            {
                **it,
                "installed_dir": inst_map.get(it["id"]) or inst_map.get(it["skill_dir"], ""),
            }
            for it in cached["items"]
        ]
        out["cached"] = True
        return out

    params: dict[str, Any] = {"sortBy": "score", "page": pg, "pageSize": lim}
    if q:
        params["keyword"] = q
    try:
        client = _get_http_client()
        r = await client.get(f"{SKILLHUB_BASE}/skills", params=params)
        r.raise_for_status()
        body = r.json()
    except Exception as exc:
        return {"ok": False, "error": f"连接腾讯 SkillHub 失败：{exc}", "items": []}

    data = body.get("data") or {}
    raw_skills = data.get("skills") or []
    total = int(data.get("total") or len(raw_skills))
    inst_map = installed_skill_map(scan_installed_skills())

    items = []
    for s in raw_skills:
        slug = str(s.get("slug") or "").strip()
        if not slug:
            continue
        ns = s.get("namespace") or {}
        pub = s.get("publisher") or {}
        sid = f"skillhub:{slug}"
        name = str(s.get("name") or slug).strip()
        desc = str(s.get("description_zh") or s.get("description") or "").strip()[:220]
        author = str(pub.get("name") or ns.get("displayName") or s.get("ownerName") or "SkillHub").strip()
        badge = ""
        if pub.get("verified"):
            badge = "腾讯企业认证"
        elif s.get("verified"):
            badge = "官方认证"
        tags: list[str] = []
        for t in (s.get("tags") or []):
            ts = str(t).strip()
            if ts and ts not in tags:
                tags.append(ts)
        for sc in (s.get("subCategories") or []):
            sn = str((sc or {}).get("name") or "").strip()
            if sn and sn not in tags:
                tags.append(sn)
        skill_url = f"https://skillhub.cn/skills/{slug}"
        upstream = str(s.get("upstream_url") or "").strip()
        items.append(
            {
                "id": sid,
                "source": "skillhub",
                "name": name,
                "skill_dir": slugify_skill_dir(slug),
                "author": author,
                "badge": badge,
                "description": desc,
                "stars": s.get("stars"),
                "downloads": s.get("downloads"),
                "installs": s.get("installs"),
                "tags": tags[:4],
                "version": str(s.get("version") or ""),
                "github_url": upstream or skill_url,
                "skill_url": skill_url,
                "repo": "",
                "branch": "",
                "subpath": "",
                "skill_slug": slug,
                "installed_dir": inst_map.get(sid) or inst_map.get(slugify_skill_dir(slug), ""),
            }
        )

    has_more = (pg * lim) < total and len(items) > 0
    res = {
        "ok": True,
        "source": "skillhub",
        "query": q,
        "page": pg,
        "total": total,
        "has_more": has_more,
        "items": items,
    }
    _cache_set(cache_key, res)
    return res


# ---------------------------------------------------------------------------
# 一键下载并安装完整技能目录到 ~/.gemini/config/skills/<skill_dir>/
# ---------------------------------------------------------------------------


def _extract_relative_asset_links(md_text: str) -> list[str]:
    """从 SKILL.md 中提取可能附带的相对脚本/参考文档路径，用于超大仓降级补全。"""
    links = set()
    for m in re.finditer(r"\((?:\./)?([A-Za-z0-9_\-/]+\.(?:md|py|js|mjs|sh|ps1|json|txt|yaml|yml))\)", md_text or ""):
        rel = m.group(1).strip("/")
        if not rel.startswith("http") and ".." not in rel and rel.lower() != "skill.md":
            links.add(rel)
    return sorted(links)[:16]


async def install_skill_to_local(
    skill_dir: str,
    display_name: str = "",
    description: str = "",
    github_url: str = "",
    repo: str = "",
    branch: str = "",
    subpath: str = "",
    skill_slug: str = "",
    source: str = "skillsmp",
    source_id: str = "",
    overwrite: bool = True,
) -> dict[str, Any]:
    """将远程 Skill（含 SKILL.md 及同级 scripts/references 文件）安装到本地全局 skills 目录。"""
    # 1. 先定位准确的 SKILL.md
    loc = await locate_skill_markdown(
        repo=repo,
        branch=branch,
        subpath=subpath,
        github_url=github_url,
        skill_slug=skill_slug or skill_dir,
        source=source,
    )
    if not loc.get("ok"):
        return loc

    clean_dir = slugify_skill_dir(skill_dir or loc.get("suggested_dir") or loc.get("name") or "custom-skill")
    SKILLS_ROOT.mkdir(parents=True, exist_ok=True)
    target_dir = (SKILLS_ROOT / clean_dir).resolve()
    if SKILLS_ROOT.resolve() not in target_dir.parents:
        return {"ok": False, "error": "检测到非法安装路径，已拒绝写入。"}

    if target_dir.exists() and not overwrite:
        return {"ok": False, "error": f"技能目录「{clean_dir}」已存在，请更换目录名或允许覆盖。"}

    final_repo = loc.get("repo") or ""
    final_branch = loc.get("branch") or "main"
    final_subpath = (loc.get("subpath") or "").strip("/")
    md_text = loc["markdown"]

    written_files: list[str] = []
    bundle_mode = "raw_single"

    # 先清理或创建目标目录
    if target_dir.exists():
        shutil.rmtree(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    # 2. 优先提取完整技能包（腾讯 SkillHub ZIP 或 GitHub 轻量 zipball，含 scripts/、references/）
    async with httpx.AsyncClient(timeout=22.0, headers=HTTP_HEADERS) as client:
        extracted_from_zip = False
        if _is_skillhub_target(source, github_url):
            slug = (skill_slug or skill_dir or "").strip()
            zip_bytes = await _fetch_skillhub_zip(client, slug)
            if zip_bytes:
                found = _extract_skill_md_from_zip(zip_bytes)
                want_prefix = (found[0] + "/") if (found and found[0]) else ""
                try:
                    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
                        total_bytes = 0
                        for info in zf.infolist():
                            if info.is_dir():
                                continue
                            norm = info.filename.replace("\\", "/").lstrip("/")
                            if want_prefix and not norm.startswith(want_prefix):
                                continue
                            rel = norm[len(want_prefix):].lstrip("/") if want_prefix else norm
                            if not rel or ".." in Path(rel).parts or rel.startswith("."):
                                continue
                            if len(written_files) >= MAX_SKILL_FILES:
                                break
                            data = zf.read(info)
                            total_bytes += len(data)
                            if total_bytes > MAX_SKILL_TOTAL_BYTES:
                                break
                            dest = (target_dir / rel).resolve()
                            if target_dir not in dest.parents and dest != target_dir:
                                continue
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            dest.write_bytes(data)
                            written_files.append(rel)
                        if (target_dir / "SKILL.md").exists():
                            extracted_from_zip = True
                            bundle_mode = "skillhub_zip"
                except Exception:
                    extracted_from_zip = False
        elif final_repo:
            zip_bytes = await _stream_zip_with_limit(client, final_repo, final_branch)
            if zip_bytes:
                try:
                    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
                        names = zf.namelist()
                        root_prefix = names[0].split("/")[0] + "/" if names else ""
                        want_prefix = root_prefix + (final_subpath + "/" if final_subpath else "")
                        total_bytes = 0
                        for info in zf.infolist():
                            if info.is_dir() or not info.filename.startswith(want_prefix):
                                continue
                            rel = info.filename[len(want_prefix):].lstrip("/")
                            if not rel or ".." in Path(rel).parts or rel.startswith("."):
                                continue
                            if len(written_files) >= MAX_SKILL_FILES:
                                break
                            data = zf.read(info)
                            total_bytes += len(data)
                            if total_bytes > MAX_SKILL_TOTAL_BYTES:
                                break
                            dest = (target_dir / rel).resolve()
                            if target_dir not in dest.parents and dest != target_dir:
                                continue
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            dest.write_bytes(data)
                            written_files.append(rel)
                        if (target_dir / "SKILL.md").exists():
                            extracted_from_zip = True
                            bundle_mode = "full_zip_bundle"
                except Exception:
                    extracted_from_zip = False

        # 3. 降级方案（超大仓库如 DB-GPT / openclaw 或非 GitHub 链接）：写入 SKILL.md + 自动抓取相对引用文件
        if not extracted_from_zip:
            (target_dir / "SKILL.md").write_text(md_text, encoding="utf-8")
            written_files = ["SKILL.md"]
            if final_repo:
                rel_links = _extract_relative_asset_links(md_text)
                for rel in rel_links:
                    repo_rel = f"{final_subpath}/{rel}" if final_subpath else rel
                    try:
                        rr = await client.get(_raw_url(final_repo, final_branch, repo_rel), follow_redirects=True)
                        if rr.status_code == 200 and rr.content and len(rr.content) <= 512_000:
                            dest = (target_dir / rel).resolve()
                            if target_dir in dest.parents:
                                dest.parent.mkdir(parents=True, exist_ok=True)
                                dest.write_bytes(rr.content)
                                written_files.append(rel)
                    except Exception:
                        continue
                if len(written_files) > 1:
                    bundle_mode = "raw_with_assets"

    # 写入市场管理元数据（不影响 Antigravity 读取 SKILL.md）
    meta = {
        "managed_by_market": True,
        "display_name": (display_name or loc.get("name") or clean_dir).strip(),
        "description": (description or loc.get("description") or "").strip(),
        "source": source,
        "source_id": source_id or f"{final_repo}/{final_subpath or clean_dir}",
        "github_url": loc.get("github_url") or github_url,
        "bundle_mode": bundle_mode,
        "file_count": len(written_files),
        "installed_at": datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S"),
    }
    (target_dir / ".cn_skill_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    installed_skills = scan_installed_skills(force=True)
    return {
        "ok": True,
        "skill_dir": clean_dir,
        "skill_path": str(target_dir),
        "file_count": len(written_files),
        "files": written_files[:20],
        "bundle_mode": bundle_mode,
        "installed_skills": installed_skills,
        "message": (
            f"已安装技能「{meta['display_name']}」（共 {len(written_files)} 个文件）到 {target_dir}。"
            "可在对话中使用 /" + clean_dir + " 或打开「快捷指令台 → 刷新」一键调用！"
        ),
    }


def uninstall_local_skill(skill_dir: str) -> dict[str, Any]:
    name = (skill_dir or "").strip()
    if not name or "/" in name or "\\" in name or ".." in name:
        return {"ok": False, "error": "非法技能目录名。"}
    target = (SKILLS_ROOT / name).resolve()
    if not SKILLS_ROOT.exists() or SKILLS_ROOT.resolve() not in target.parents or not target.exists():
        return {"ok": False, "error": f"未找到已安装的技能「{name}」。"}
    try:
        shutil.rmtree(target)
    except Exception as exc:
        return {"ok": False, "error": f"卸载技能失败：{exc}"}
    return {
        "ok": True,
        "removed": name,
        "installed_skills": scan_installed_skills(force=True),
        "message": f"已卸载个人技能「{name}」。",
    }

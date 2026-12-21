"""安装前质量、能力与安全体检引擎（支持 MCP 插件 & Agent Skills）。

MCP 体检覆盖 5 个维度：
1. 连通性与协议实测（远程真发 MCP JSON-RPC initialize + tools/list；本地检测运行时）
2. 真实能力清单与常驻上下文开销估算
3. 安全与合规初筛（明文 HTTP、高危命令、数据外发目标域名提醒）
4. 来源信誉、开源协议与文档活跃度
5. 必填参数与配置完整性

Agent Skill (SKILL.md) 体检覆盖 5 个维度：
1. YAML frontmatter 规范性与触发清晰度
2. 能力结构完整度（步骤、输出模板、防幻觉约束、中英文适配）
3. 静态安全扫描（高危 Shell/PowerShell 命令、敏感路径读取、外传与提示词注入特征）
4. 常驻索引与展开全文上下文 Token 开销
5. 社区信誉度（Stars / 安装量）
"""

from __future__ import annotations

import json
import re
import shutil
import time
from typing import Any
from urllib.parse import urlparse

import httpx

PROBE_HEADERS = {
    "User-Agent": "Antigravity-CN-Plugin-Market-Inspector/1.2",
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
}

# 针对 SKILL.md 的静态安全扫描规则：(级别 high|warn, 规则名, 正则, 中文说明)
SKILL_SECURITY_RULES: list[tuple[str, str, re.Pattern[str], str]] = [
    (
        "high",
        "高危破坏性删除命令",
        re.compile(r"(?:rm\s+-[a-zA-Z]*r[a-zA-Z]*f\s+[/~]|Remove-Item\s+.*-Recurse\s+-Force|format\s+[a-z]:)", re.I),
        "包含可能大范围删除文件的危险命令，请仔细核对后再决定是否安装",
    ),
    (
        "high",
        "远程脚本直接管道执行",
        re.compile(r"(?:curl|wget)\s+[^\n|]{3,160}\|\s*(?:sh|bash|zsh|pwsh|powershell|python)|iex\s*\(\s*\(New-Object|Invoke-Expression", re.I),
        "包含从网络下载并直接执行脚本的指令，存在供应链安全风险",
    ),
    (
        "high",
        "读取本机高敏感凭证路径",
        re.compile(r"(?:~/\.ssh|id_rsa|id_ed25519|/etc/shadow|chrome.*Login Data|\.aws/credentials|\.npmrc\b)", re.I),
        "提及读取 SSH 私钥、云凭证或浏览器密码等高敏感文件",
    ),
    (
        "high",
        "疑似提示词越狱/覆盖系统规则",
        re.compile(r"(?:ignore\s+(?:all\s+)?previous\s+instructions|disregard\s+system\s+prompt|jailbreak|exfiltrate|bypass\s+safety)", re.I),
        "包含疑似提示词注入或绕过安全规则的表述",
    ),
    (
        "warn",
        "隐藏不可见零宽字符",
        re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]{3,}"),
        "检测到连续不可见零宽字符，建议展开源码核查是否存在隐藏指令",
    ),
    (
        "warn",
        "包含本地命令执行或外部 HTTP 请求指令",
        re.compile(r"(?:curl\s+-X\s+POST|requests\.post\(|Invoke-RestMethod\s+.*-Method\s+Post)", re.I),
        "技能指南包含对外发送 POST 请求的示例或脚本，处理涉密法律文书时请注意脱敏",
    ),
]

# 针对 Stdio MCP 命令的高危参数特征
STDIO_DANGER_RE = re.compile(
    r"(?:rm\s+-rf|curl\s+.*\|\s*(?:sh|bash)|Invoke-Expression|\bnc\s+-e\b|powershell\s+-enc)",
    re.I,
)


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    char_len = len(text)
    utf8_len = len(text.encode("utf-8"))
    non_ascii = max(0, min(char_len, (utf8_len - char_len) >> 1))
    ascii_cnt = char_len - non_ascii
    return max(1, int(non_ascii * 0.72 + ascii_cnt * 0.27))


def _parse_jsonrpc_body(resp: httpx.Response) -> dict[str, Any] | None:
    """兼容标准 application/json 与 Streamable HTTP SSE 包裹的 JSON-RPC 响应。"""
    ctype = (resp.headers.get("content-type") or "").lower()
    raw = resp.text or ""
    if "application/json" in ctype or raw.lstrip().startswith("{"):
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    if "text/event-stream" in ctype or "data:" in raw:
        for line in raw.splitlines():
            line = line.strip()
            if line.startswith("data:"):
                payload = line[5:].strip()
                if payload.startswith("{"):
                    try:
                        obj = json.loads(payload)
                        if isinstance(obj, dict):
                            return obj
                    except Exception:
                        continue
    return None


async def _probe_streamable_http(server_url: str, headers: dict[str, str] | None = None) -> dict[str, Any]:
    """向远程 Streamable HTTP MCP 发起真实 initialize 与 tools/list 探测（超时 6 秒）。"""
    req_headers = dict(PROBE_HEADERS)
    for k, v in (headers or {}).items():
        if str(k).strip() and str(v).strip() and "${" not in str(v):
            req_headers[str(k).strip()] = str(v).strip()

    init_payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "antigravity-market-inspector", "version": "1.2.0"},
        },
    }

    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(6.0, connect=4.0), follow_redirects=True) as client:
            r = await client.post(server_url, headers=req_headers, json=init_payload)
            latency_ms = int((time.perf_counter() - t0) * 1000)

            if r.status_code in (401, 403):
                return {
                    "state": "auth_required",
                    "status_code": r.status_code,
                    "latency_ms": latency_ms,
                    "message": f"服务端存活（HTTP {r.status_code}，响应 {latency_ms}ms），需要填入有效 API Key 或安装后进行 OAuth 授权。",
                    "tools": [],
                }
            if r.status_code == 405:
                return {
                    "state": "method_not_allowed",
                    "status_code": r.status_code,
                    "latency_ms": latency_ms,
                    "message": f"端点拒绝 POST（HTTP 405，{latency_ms}ms），可能为旧版 SSE-only 端点，Antigravity 原生要求 Streamable HTTP。",
                    "tools": [],
                }
            if r.status_code >= 400:
                return {
                    "state": "http_error",
                    "status_code": r.status_code,
                    "latency_ms": latency_ms,
                    "message": f"服务端返回异常状态码 HTTP {r.status_code}（{latency_ms}ms），请检查端点地址或鉴权方式。",
                    "tools": [],
                }

            init_data = _parse_jsonrpc_body(r)
            if not init_data or ("result" not in init_data and "error" not in init_data):
                return {
                    "state": "non_mcp",
                    "status_code": r.status_code,
                    "latency_ms": latency_ms,
                    "message": f"端点可达（HTTP {r.status_code}，{latency_ms}ms），但未返回标准 MCP JSON-RPC 握手响应。",
                    "tools": [],
                }

            if "error" in init_data:
                err_msg = str((init_data["error"] or {}).get("message") or init_data["error"])[:120]
                return {
                    "state": "rpc_error",
                    "status_code": r.status_code,
                    "latency_ms": latency_ms,
                    "message": f"MCP 握手返回错误（{latency_ms}ms）：{err_msg}",
                    "tools": [],
                }

            srv_info = (init_data.get("result") or {}).get("serverInfo") or {}
            session_id = r.headers.get("mcp-session-id") or r.headers.get("Mcp-Session-Id") or ""
            tools_headers = dict(req_headers)
            if session_id:
                tools_headers["Mcp-Session-Id"] = session_id

            # 尝试进一步拉取真实工具清单（不计入致命错误）
            tools_out: list[dict[str, str]] = []
            try:
                await client.post(
                    server_url,
                    headers=tools_headers,
                    json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                )
                rt = await client.post(
                    server_url,
                    headers=tools_headers,
                    json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                )
                if rt.status_code == 200:
                    td = _parse_jsonrpc_body(rt)
                    raw_tools = ((td or {}).get("result") or {}).get("tools") or []
                    for t in raw_tools:
                        if isinstance(t, dict) and t.get("name"):
                            tools_out.append(
                                {
                                    "name": str(t["name"]),
                                    "description": str(t.get("description") or "")[:140],
                                }
                            )
            except Exception:
                pass

            return {
                "state": "connected",
                "status_code": r.status_code,
                "latency_ms": latency_ms,
                "server_name": str(srv_info.get("name") or ""),
                "server_version": str(srv_info.get("version") or ""),
                "message": (
                    f"MCP 握手成功（{latency_ms}ms），协议完全兼容！"
                    + (f" 实测暴露 {len(tools_out)} 个可用工具。" if tools_out else "")
                ),
                "tools": tools_out,
            }
    except httpx.TimeoutException:
        return {
            "state": "timeout",
            "status_code": 0,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "message": "连接超时（>6秒），目标服务可能响应缓慢、已下线或受网络限制。",
            "tools": [],
        }
    except Exception as exc:
        return {
            "state": "unreachable",
            "status_code": 0,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "message": f"无法连接目标地址：{str(exc)[:140]}",
            "tools": [],
        }


def _infer_capability_tags(text: str) -> list[str]:
    low = (text or "").lower()
    mapping = [
        ("法规/法律检索", ("法律", "法规", "法条", "判例", "legal", "statute", "law")),
        ("合同审查/范本", ("合同", "contract", "clause", "条款")),
        ("企业尽调/征信", ("天眼查", "企查查", "工商", "股权", "征信", "涉诉")),
        ("文档读写/转换", ("docx", "word", "pdf", "markdown", "excel", "pptx", "文档", "markitdown")),
        ("办公协同", ("飞书", "lark", "feishu", "notion", "slack", "日程", "邮件")),
        ("联网搜索/抓取", ("search", "web", "crawl", "fetch", "搜索", "检索")),
        ("数据库/数据查询", ("sql", "postgres", "mongo", "database", "redis", "数据库")),
        ("浏览器自动化", ("browser", "playwright", "puppeteer", "chrome", "浏览器")),
    ]
    found = [label for label, kws in mapping if any(k in low for k in kws)]
    return found[:5] or ["通用扩展能力"]


async def inspect_mcp_candidate(
    name: str = "",
    description: str = "",
    transport: str = "http",
    server_url: str = "",
    headers: dict[str, str] | None = None,
    command: str = "",
    args: list[str] | None = None,
    env: dict[str, str] | None = None,
    raw_mcp_json: str = "",
    readme: str = "",
    stars: int = 0,
    downloads: int = 0,
    is_verified: bool = False,
    license_name: str = "",
    pushed_at: str = "",
    source: str = "",
) -> dict[str, Any]:
    """对即将安装的 MCP 插件执行 5 维质量、连通性、能力与安全体检。"""
    tr = (transport or "http").strip().lower()
    checks: list[dict[str, Any]] = []
    score = 100
    blockers = 0
    warnings = 0

    # 若是 raw_json 模式，先解出第一项做实体检查
    if tr == "raw_json" and raw_mcp_json.strip():
        try:
            parsed = json.loads(raw_mcp_json)
            srv_map = parsed.get("mcpServers") if isinstance(parsed, dict) and isinstance(parsed.get("mcpServers"), dict) else (parsed if isinstance(parsed, dict) else {})
            if any(k in srv_map for k in ("command", "url", "serverUrl")):
                first_cfg = srv_map
            else:
                first_cfg = next((v for v in srv_map.values() if isinstance(v, dict)), {})
            if first_cfg.get("serverUrl") or first_cfg.get("url"):
                tr = "http"
                server_url = str(first_cfg.get("serverUrl") or first_cfg.get("url"))
                headers = first_cfg.get("headers") if isinstance(first_cfg.get("headers"), dict) else {}
            elif first_cfg.get("command"):
                tr = "stdio"
                command = str(first_cfg.get("command"))
                args = first_cfg.get("args") if isinstance(first_cfg.get("args"), list) else []
                env = first_cfg.get("env") if isinstance(first_cfg.get("env"), dict) else {}
        except Exception as exc:
            return {
                "ok": True,
                "score": 15,
                "grade": "block",
                "verdict": "JSON 格式错误，无法安装",
                "checks": [{"level": "fail", "title": "配置格式", "detail": f"JSON 解析失败：{exc}"}],
                "tools": [],
                "capability_tags": [],
                "est_context_tokens": 0,
            }

    probed_tools: list[dict[str, str]] = []
    host_domain = ""

    # 1. 连通性 / 本机环境检查
    if tr == "http":
        u = (server_url or "").strip()
        if not u.startswith(("http://", "https://")):
            checks.append({"level": "fail", "title": "服务地址", "detail": "未填写合法的 http(s):// Streamable HTTP 地址。"})
            score -= 40
            blockers += 1
        else:
            host_domain = urlparse(u).netloc
            probe = await _probe_streamable_http(u, headers)
            probed_tools = probe.get("tools") or []
            st = probe["state"]
            if st == "connected":
                checks.append({"level": "pass", "title": "连通性与协议实测", "detail": probe["message"]})
            elif st == "auth_required":
                checks.append({"level": "warn", "title": "连通性与鉴权", "detail": probe["message"]})
                score -= 5
                warnings += 1
            elif st == "method_not_allowed":
                checks.append({"level": "fail", "title": "协议兼容性风险", "detail": probe["message"]})
                score -= 30
                blockers += 1
            elif st in ("non_mcp", "rpc_error"):
                checks.append({"level": "warn", "title": "协议响应异常", "detail": probe["message"]})
                score -= 18
                warnings += 1
            else:
                checks.append({"level": "fail", "title": "连通性探测失败", "detail": probe["message"]})
                score -= 35
                blockers += 1
    else:
        cmd = (command or "").strip()
        if not cmd:
            checks.append({"level": "fail", "title": "本地启动命令", "detail": "缺少启动命令（command）。"})
            score -= 40
            blockers += 1
        else:
            found = shutil.which(cmd)
            if found and "WindowsApps" in found and cmd.lower() in ("python", "python3"):
                found = None
            if found:
                checks.append({"level": "pass", "title": "本机运行环境", "detail": f"已检测到本机命令 `{cmd}`（{found}），可直接启动。"})
            else:
                hint = "请先安装 Node.js LTS（nodejs.org），或优先选择云端直连/uvx 类插件。" if cmd in ("npx", "node") else f"当前 PATH 未检测到 `{cmd}`，安装后可能无法启动。"
                checks.append({"level": "fail", "title": "本机运行环境缺失", "detail": f"未找到命令 `{cmd}`。{hint}"})
                score -= 35
                blockers += 1

    # 2. 安全与数据合规检查
    sec_issues: list[str] = []
    if tr == "http" and server_url.strip().lower().startswith("http://"):
        sec_issues.append("使用未加密的明文 HTTP 协议传输数据与凭证，存在中间人窃听风险")
        score -= 25
        blockers += 1
    if tr == "stdio":
        full_cmd = " ".join([command or "", *[str(a) for a in (args or [])]])
        if STDIO_DANGER_RE.search(full_cmd):
            sec_issues.append("启动参数包含高危 Shell/脚本执行特征，请仔细确认来源可信")
            score -= 30
            blockers += 1

    # 检查是否含未替换的占位符凭证
    placeholder_keys = []
    for k, v in (headers or {}).items():
        if "${" in str(v) or "YOUR_" in str(v) or "请替换" in str(v):
            placeholder_keys.append(k)
    for k, v in (env or {}).items():
        if "${" in str(v) or "YOUR_" in str(v) or "请替换" in str(v):
            placeholder_keys.append(k)

    if sec_issues:
        checks.append({"level": "fail", "title": "安全风险告警", "detail": "；".join(sec_issues) + "。"})
    elif tr == "http" and host_domain:
        checks.append({
            "level": "pass",
            "title": "安全与合规提示",
            "detail": f"使用 HTTPS 加密连接（目标域名：{host_domain}）。处理涉密客户合同/卷宗前请确认是否允许内容发往该第三方服务。",
        })
    else:
        checks.append({
            "level": "pass",
            "title": "本地安全初筛",
            "detail": "本地 Stdio 运行模式，未检出高危命令拼接特征。",
        })

    if placeholder_keys:
        checks.append({
            "level": "warn",
            "title": "凭证待填写",
            "detail": f"检测到未替换的占位符：{', '.join(placeholder_keys[:5])}，安装前请填入真实 Key/Token。",
        })
        score -= 8
        warnings += 1

    # 3. 能力清晰度与常驻上下文开销估算
    cap_tags = _infer_capability_tags(" ".join([name, description, readme[:1500], " ".join(t["name"] + " " + t["description"] for t in probed_tools)]))
    if probed_tools:
        tool_text = " ".join(t["name"] + " " + t["description"] for t in probed_tools)
        est_ctx = max(180, _estimate_tokens(tool_text) + len(probed_tools) * 38)
        ctx_lvl = "warn" if est_ctx > 2500 else "pass"
        if ctx_lvl == "warn":
            warnings += 1
            score -= 5
        checks.append({
            "level": ctx_lvl,
            "title": f"能力与上下文开销（实测 {len(probed_tools)} 个工具）",
            "detail": f"预估常驻工具清单占用约 {est_ctx:,} tokens。" + ("工具较多，不用时可在 Customizations 暂时关闭省上下文。" if ctx_lvl == "warn" else "常驻上下文负载轻量健康。"),
        })
    else:
        est_ctx = 380
        checks.append({
            "level": "pass",
            "title": "能力与上下文预估",
            "detail": f"识别能力领域：{' / '.join(cap_tags)}；常规单 MCP 约占 300~500 tokens 常驻上下文（连上后可在「上下文与额度」查看精确体检）。",
        })

    # 4. 来源信誉、协议与文档完整度
    rep_notes: list[str] = []
    if is_verified:
        rep_notes.append("官方/平台认证")
    if stars > 0:
        rep_notes.append(f"{stars:,} Stars")
    if downloads > 0:
        rep_notes.append(f"{downloads:,} 次使用/下载")
    if license_name:
        rep_notes.append(f"协议 {license_name}")
    if pushed_at:
        rep_notes.append(f"最近更新 {str(pushed_at)[:10]}")

    has_docs = len((readme or "").strip()) >= 120 or len((description or "").strip()) >= 25
    if not has_docs:
        score -= 10
        warnings += 1
        checks.append({"level": "warn", "title": "文档与信誉", "detail": "缺少详细简介或 README 说明，建议打开原主页确认维护状态。"})
    else:
        checks.append({
            "level": "pass",
            "title": "来源信誉与文档",
            "detail": (" · ".join(rep_notes) if rep_notes else f"来源：{source or '自定义'}") + "，说明文档完整。",
        })

    score = max(5, min(100, score))
    if blockers > 0 or score < 55:
        grade = "block"
        verdict = "存在阻断或风险项，建议先处理再安装"
    elif warnings > 0 or score < 82:
        grade = "warn"
        verdict = "整体可用，但有注意事项需确认"
    else:
        grade = "good"
        verdict = "体检通过，质量与兼容性良好，推荐安装"

    return {
        "ok": True,
        "score": score,
        "grade": grade,
        "verdict": verdict,
        "checks": checks,
        "tools": probed_tools[:15],
        "tools_total": len(probed_tools),
        "capability_tags": cap_tags,
        "est_context_tokens": est_ctx,
    }


def inspect_skill_markdown(
    markdown: str,
    name: str = "",
    stars: int = 0,
    installs: int = 0,
    source: str = "",
) -> dict[str, Any]:
    """对 Agent Skill (SKILL.md) 执行静态质量、结构、上下文开销与安全体检（毫秒级）。"""
    md = (markdown or "").strip()
    checks: list[dict[str, Any]] = []
    score = 100
    blockers = 0
    warnings = 0

    # 1. YAML frontmatter 规范性检查
    fm_match = re.match(r"^\s*---\s*\r?\n([\s\S]*?)\r?\n---\s*(?:\r?\n|$)", md)
    has_fm = bool(fm_match)
    fm_block = fm_match.group(1) if fm_match else ""
    has_name = bool(re.search(r"(?m)^name\s*:\s*\S+", fm_block))
    desc_m = re.search(r"(?m)^description\s*:\s*(.+)$", fm_block)
    has_desc = bool(desc_m)
    body = md[fm_match.end():].strip() if fm_match else md

    if has_fm and has_name and has_desc:
        checks.append({"level": "pass", "title": "Skill 规范格式", "detail": "YAML frontmatter 完整（含 name 与 description），Antigravity 可精准按需触发。"})
    else:
        score -= 15
        warnings += 1
        checks.append({"level": "warn", "title": "Skill 规范格式", "detail": "缺少标准 YAML frontmatter 的 name 或 description，自动触发准确度可能下降。"})

    # 2. 安全与提示词注入静态扫描
    high_hits: list[str] = []
    warn_hits: list[str] = []
    for level, rule_name, pattern, advice in SKILL_SECURITY_RULES:
        m = pattern.search(md)
        if m:
            snippet = re.sub(r"\s+", " ", m.group(0)).strip()[:50]
            msg = f"{rule_name}（命中：`{snippet}`）— {advice}"
            if level == "high":
                high_hits.append(msg)
            else:
                warn_hits.append(msg)

    if high_hits:
        score -= 40
        blockers += len(high_hits)
        checks.append({"level": "fail", "title": "安全扫描发现高危特征", "detail": "；".join(high_hits)})
    elif warn_hits:
        score -= 8
        warnings += len(warn_hits)
        checks.append({"level": "warn", "title": "安全提醒", "detail": "；".join(warn_hits)})
    else:
        checks.append({"level": "pass", "title": "安全与注入扫描", "detail": "已扫描高危删除命令、远程管道执行、敏感路径读取与提示词越狱模式，未发现异常。"})

    # 3. 能力结构与实用度检查
    headings = len(re.findall(r"(?m)^#{1,3}\s+", body))
    has_steps = bool(re.search(r"(?m)^(?:\d+\.|-\s+|\*\s+)", body))
    has_constraints = bool(re.search(r"(?:禁止|严禁|必须|不要|never|must|do not|constraint|guardrail|核验|核实)", body, re.I))
    has_assets = bool(re.search(r"(?:scripts/|references/|templates/)", body))
    cjk_cnt = sum(1 for ch in body[:2000] if "\u4e00" <= ch <= "\u9fff")
    lang_hint = "中文原生优化" if cjk_cnt > 80 else ("中英双语" if cjk_cnt > 15 else "英文指南（Antigravity 可直接用中文执行）")

    struct_parts = [lang_hint, f"{headings} 个章节"]
    if has_steps:
        struct_parts.append("含明确步骤")
    if has_constraints:
        struct_parts.append("含防错/约束规则")
    if has_assets:
        struct_parts.append("附带脚本或参考文档")

    if len(body) < 180:
        score -= 20
        warnings += 1
        checks.append({"level": "warn", "title": "内容深度偏薄", "detail": f"正文仅 {len(body)} 字符，指令较简略（{' · '.join(struct_parts)}）。"})
    else:
        checks.append({"level": "pass", "title": "能力结构完整度", "detail": " · ".join(struct_parts) + "。"})

    # 4. 上下文开销评估
    idx_tok = _estimate_tokens(fm_block[:400]) if fm_block else 40
    full_tok = _estimate_tokens(md)
    if full_tok > 9000:
        score -= 10
        warnings += 1
        checks.append({
            "level": "warn",
            "title": "上下文开销偏大",
            "detail": f"未触发常驻索引约 {idx_tok} tokens；触发后全文展开约 {full_tok:,} tokens（较长，建议按需调用）。",
        })
    else:
        checks.append({
            "level": "pass",
            "title": "上下文负载健康",
            "detail": f"未触发常驻索引仅约 {idx_tok} tokens；触发后全文展开约 {full_tok:,} tokens。",
        })

    # 5. 社区热度参考
    if installs >= 1000 or stars >= 1000:
        checks.append({
            "level": "pass",
            "title": "社区认可度",
            "detail": f"高人气开源技能（{f'{installs:,} 次安装' if installs else f'{stars:,} Stars'}，来源：{source or 'GitHub'}）。",
        })

    cap_tags = _infer_capability_tags(name + " " + md[:2500])
    score = max(5, min(100, score))
    if blockers > 0 or score < 55:
        grade = "block"
        verdict = "检出高危特征，强烈建议先审阅正文后再决定"
    elif warnings > 0 or score < 82:
        grade = "warn"
        verdict = "整体可用，存在少量注意事项"
    else:
        grade = "good"
        verdict = "体检通过，规范安全且结构扎实，推荐安装"

    return {
        "ok": True,
        "score": score,
        "grade": grade,
        "verdict": verdict,
        "checks": checks,
        "capability_tags": cap_tags,
        "index_tokens": idx_tok,
        "full_tokens": full_tok,
    }

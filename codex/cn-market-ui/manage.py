"""User-initiated Skill management for the local MCP App."""
import hashlib, io, json, re, secrets, time, tomllib, zipfile, os, tempfile, subprocess
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote

HOME=Path.home()
CODEX=HOME/'.codex'
ROOT=CODEX/'skills'
STORE=CODEX/'cn-market-managed'
G=Path(__file__).resolve().parent/'server'
pending={}
class Conflict(Exception):pass
def require(ok,why):
    if not ok:raise Conflict(why)
def valid(s):
    return isinstance(s,str) and re.fullmatch('[a-z0-9][a-z0-9_-]{0,79}',s) and not Path(s).is_reserved()
def plain(p):
    return not (p.is_symlink() or p.is_junction())
def digest(files):
    return hashlib.sha256(json.dumps({k:hashlib.sha256(v).hexdigest() for k,v in files.items()},sort_keys=True).encode()).hexdigest()
def tree(p):
    require(p.is_dir() and plain(p),'目录异常，已停止')
    result={}
    for f in p.rglob('*'):
        require(plain(f),'目录包含链接')
        if f.is_file():result[f.relative_to(p).as_posix()]=f.read_bytes()
    return result
def field(md,k):
    m=re.search(r'(?m)^'+k+r':[ \t]*([^\r\n]+)',md)
    return m[1].strip(" '\"") if m else ''
def config():
    if not (CODEX/'config.toml').exists():return {}
    return tomllib.loads((CODEX/'config.toml').read_text('utf-8-sig'))
def receipts():
    return {f.stem:json.loads(f.read_text('utf8')) for f in STORE.glob('*.json') if valid(f.stem)}
def names():
    for base in (ROOT,HOME/'.agents/skills',ROOT/'.system'):
        for f in base.glob('*/SKILL.md'):
            yield f.parent.name,field(f.read_text('utf-8-sig',errors='replace'),'name'),base
def inventory():
    rows=[]; rec=receipts();cfg=config()
    def add(k,title,kind,state,desc='',**kw):
        rows.append(dict(id=k,name=title,type=kind,state=state,desc=desc or state,group='其他',hint='',url='',**kw))
    for n,name,b in names():
        if b==ROOT/'.system':continue
        owned=b==ROOT and n in rec and rec[n]['active']
        state='市场管理' if owned else ('个人技能' if b==ROOT else '共享技能')
        d=field((b/n/'SKILL.md').read_text('utf-8-sig',errors='replace'),'description')
        add(n,name or n,'技能',state,d[:260],owned=owned,origin=rec[n]['origin'] if owned else '')
    for n,r in rec.items():
        if not r['active']:add(n,n,'技能','已归档',owned=True,origin=r['origin'])
    for k,v in cfg.get('plugins',{}).items():
        n,_,m=k.partition('@')
        capabilities=[]
        if valid(n) and valid(m):
            manifests=list((CODEX/'plugins/cache'/m/n).glob('*/.codex-plugin/plugin.json'))
            if manifests:
                try:
                    path=max(manifests,key=lambda p:p.stat().st_mtime_ns)
                    manifest=json.loads(path.read_text('utf-8-sig'))
                    capabilities=['最近缓存 '+path.parent.parent.name]+[title for key,title in [('mcpServers','MCP 服务'),('skills','技能'),('hooks','自动钩子'),('apps','应用连接')] if manifest.get(key)]
                    for d,title in [('skills','技能'),('hooks','自动钩子'),('.mcp.json','MCP 服务')]:
                        if (path.parent.parent/d).exists() and title not in capabilities:capabilities.append(title)
                except (ValueError,OSError,AttributeError):pass
        add(k,{'cn-market-ui':'中文插件市场','cn-text-check-demo':'中文校对助手（演示）'}.get(n,n),'插件','已启用' if v.get('enabled',True) else '已停用',k,native=m,capabilities=capabilities)
    for n,v in cfg.get('mcp_servers',{}).items():
        if v.get('enabled',True):add(n,n,'MCP','已配置','已登记 MCP，连接状态需另行验证。')
    return rows
def archive_directory(client,repo,branch,sub):
    buf=io.BytesIO()
    with client.stream('GET',f'https://codeload.github.com/{repo}/zip/{branch}') as r:
        r.raise_for_status()
        for part in r.iter_bytes():
            require(buf.tell()+len(part)<=12_000_000,'GitHub 接口限流，仓库超过备用下载上限')
            buf.write(part)
    with zipfile.ZipFile(buf) as z:
        entries=[(x.filename.partition('/')[2],x) for x in z.infolist() if not x.is_dir()]
        if not sub:
            paths=[s for s,x in entries if s.split('/')[-1]=='SKILL.md']
            require(len(paths)==1,'请粘贴单个技能的目录链接')
            sub=paths[0][:-8]
        entries=[(s[len(sub):],x) for s,x in entries if s.startswith(sub)]
        require(0<len(entries)<=30 and sum(x.file_size for s,x in entries)<4_000_000,'目录为空或超过文件上限')
        require(len(set(s.casefold() for s,x in entries))==len(entries) and all((x.external_attr>>28)!=10 and s.lower().endswith(('.md','.txt','.json')) for s,x in entries),'目录有脚本、链接或重名文件，请人工审核')
        return {s:z.read(x) for s,x in entries}

def download(origin):
    import httpx
    provider,_,item=origin.partition(':')
    require(provider=='url' or valid(item),'目录标识不支持')
    files={}
    if provider=='tx':
        with httpx.stream('GET','https://api.skillhub.cn/api/v1/download',params={'slug':item},timeout=14,follow_redirects=True) as r:
            r.raise_for_status()
            require(r.url.scheme=='https','下载地址不支持')
            buf=io.BytesIO()
            for part in r.iter_bytes():
                require(buf.tell()+len(part)<8_000_000,'包过大，请手动审核')
                buf.write(part)
        with zipfile.ZipFile(buf) as z:
            require(len(z.filelist)<=160 and sum(f.file_size for f in z.filelist)<12_000_000,'超出审核容量')
            for f in z.filelist:
                require(f.external_attr>>28!=10 and f.filename not in files,'包中包含链接或重名文件')
                if not f.is_dir():files[f.filename]=z.read(f)
    elif provider in ('url','gh'):
        if provider=='url':
            m=re.fullmatch(r'https://github\.com/([a-zA-Z0-9_-]+/[a-zA-Z0-9_.-]+)(?:/(?:tree|blob)/([\w.-]+)(?:/([\w./-]+))?)?/?',item.rstrip('/'))
            require(m and len(item)<=300 and not any(y in ('..','.') for y in item.split('/')),'请粘贴公开 GitHub 仓库、目录或 SKILL.md 链接')
            repo,ref,path=m.groups()
            branch=quote(ref or 'HEAD',safe='')
            sub=(path or '').removesuffix('SKILL.md').strip('/')
            sub=sub+'/' if sub else ''
        else:
            x=next((v for v in json.loads((G/'curated_skills.json').read_text('utf-8-sig')) if v['skill_dir']==item),None)
            require(x and re.fullmatch(r'[\w.-]+/[\w.-]+',x['repo']) and x.get('subpath'),'该项目没有独立技能目录，请查看来源')
            repo=x['repo'];branch=quote(x.get('branch') or 'main',safe='');sub=x['subpath'].strip('/')+'/'
        with httpx.Client(timeout=10) as c:
            r=c.get(f'https://api.github.com/repos/{repo}/git/trees/{branch}?recursive=1')
            if r.status_code in (403,429) and 'rate limit' in r.text.lower():
                return archive_directory(c,repo,branch,sub)
            r.raise_for_status();data=r.json()
            if provider=='url' and not sub:
                paths=[v['path'] for v in data['tree'] if v['path'].split('/')[-1]=='SKILL.md']
                require(len(paths)==1,'请使用单个技能的 GitHub 目录链接')
                sub=paths[0][:-8]
            entries=[v for v in data['tree'] if v['path'].startswith(sub) and v['type']!='tree']
            require(not data.get('truncated') and 0<len(entries)<=30 and sum(v.get('size',0) for v in entries)<4_000_000,'仓库过大或未找到完整目录，请查看来源')
            require(all(v['mode']=='100644' and v['path'].lower().endswith(('.md','.txt','.json')) for v in entries),'含脚本或非文档资源，暂不直接安装')
            for v in entries:
                r=c.get('https://raw.githubusercontent.com/'+repo+'/'+data['sha']+'/'+quote(v['path']));r.raise_for_status()
                files[v['path'][len(sub):]]=r.content
    else:raise Conflict('来源不支持')
    return files
def review(files):
    seen=set()
    for path in files:
        require(path.casefold() not in seen and len(path)<180,'包内文件重名或路径过长')
        seen.add(path.casefold())
        for part in path.split('/'):
            require(re.fullmatch(r'[\w ()-][\w. ()-]*',part) and not part.endswith((' ','.')) and not Path(part).is_reserved(),'文件路径不合规')
        require(path.lower().endswith(('.md','.txt','.json')) and path.casefold().split('/')[0] not in ('agents','hooks','scripts'),'含脚本或外部配置，仅供人工审核')
        files[path].decode('utf-8-sig')
    require('SKILL.md' in files and sum(x.lower().endswith('skill.md') for x in files)==1,'仅支持单个标准技能目录')
    md=files['SKILL.md'].decode('utf-8-sig')
    require(md.startswith('---') and '\n---' in md and field(md,'description'),'缺少技能元数据')
    name=field(md,'name');require(valid(name),'技能名不符合要求')
    return name,md
def prepare(action,item):
    if action=='inspect':
        return inspect_item(item)
    pending.clear()
    rec=receipts()
    if action=='install':
        origin=item;files=download(origin)
    else:
        require(valid(item) and item in rec,'仅允许管理本市场安装的技能')
        receipt=rec[item];origin=receipt['origin']
        if action=='restore':
            require(not receipt['active'],'已恢复')
            files=tree(STORE/item/receipt['hash'][:16])
            require(digest(files)==receipt['hash'],'归档已变动')
        else:
            require(action in ('update','remove') and receipt['active'],'无效操作')
            files=tree(ROOT/item)
            require(digest(files)==receipt['hash'],'本地内容已更改，保留原件')
            if action=='update':files=download(origin)
    name,md=review(files);h=digest(files)
    if action=='install':require(name not in rec,'有管理记录，请从已安装页更新或恢复')
    else:require(name==item,'名称变化，已停止')
    if action in ('install','restore'):check_free(name)
    if action=='update':require(h!=rec[name]['hash'],'已是相同版本，无需更新')
    if str(G) not in __import__('sys').path:__import__('sys').path.insert(0,str(G))
    import inspector
    report=inspector.inspect_skill_markdown(md,name=name)
    if action!='remove':require(report['grade']!='block','静态评估发现高风险特征，停止安装')
    key=secrets.token_hex(20)
    pending[key]=(time.monotonic()+300,action,name,origin,files,rec.get(name))
    text='\n'.join(v.decode('utf8','replace') for v in files.values())
    flags=[title for title,pattern in [('外部链接','https?://'),('凭据或 API','token|api.key|密钥|授权'),('命令或脚本','powershell|bash|python|npm |curl |命令'),('文件操作','删除|覆盖|写入|上传|delete')] if re.search(pattern,text,re.I)]
    return dict(ticket=key,name=name,origin=origin,hash=h,files=len(files),score=report['score'],tokens=report['full_tokens'],flags=flags,preview=md[:2400],grade=report['grade'],checks=report['checks'],paths=list(files))
def check_free(name):
    require(not (ROOT/name).exists() and all(name not in (n.casefold(),k.casefold()) for n,k,b in names()),'本机已有同名技能，未覆盖')
    for f in (CODEX/'plugins/cache').glob('*/*/*/skills/*/SKILL.md'):
        require(name!=f.parent.name.casefold(),'已有同名插件技能，未覆盖')
@contextmanager
def lease():
    import msvcrt
    root=Path.home()/'.zh-assist/market'
    root.mkdir(parents=True,exist_ok=True)
    with (root/'install.lock').open('a+b') as f:
        f.seek(0)
        msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
def apply(ticket):
    deadline,action,n,origin,files,prior=pending.pop(ticket)
    require(time.monotonic()<deadline,'预览已过期，请重新评估')
    h=digest(files);dest=ROOT/n
    with lease():
        require(receipts().get(n)==prior and plain(ROOT) and plain(STORE) and plain(STORE/n),'状态已变化，请刷新')
        STORE.mkdir(exist_ok=True)
        backup=None
        if action in ('install','restore'):check_free(n)
        else:
            require(digest(tree(dest))==prior['hash'],'本地文件变动，已停止')
            (STORE/n).mkdir(exist_ok=True)
            backup=STORE/n/prior['hash'][:16]
            if backup.exists():
                require(digest(tree(backup))==prior['hash'],'归档冲突')
                backup=STORE/n/(prior['hash'][:16]+'-'+secrets.token_hex(4))
        with tempfile.TemporaryDirectory(dir=STORE) as t:
            stage=Path(t)/n;stage.mkdir()
            for path,data in files.items():
                f=stage/path;f.parent.mkdir(exist_ok=True,parents=True);f.write_bytes(data)
            require(digest(tree(stage))==h,'写入校验失败')
            receipt=Path(t)/'receipt'
            receipt.write_text(json.dumps(dict(origin=origin,hash=h,active=action!='remove')),encoding='utf8')
            if backup:
                require(digest(tree(dest))==prior['hash'],'原件变化')
                dest.rename(backup)
            placed=False
            try:
                if action!='remove':
                    stage.rename(dest);placed=True
                    require(digest(tree(dest))==h,'安装回读失败')
                receipt.replace(STORE/(n+'.json'))
            except Exception:
                if placed:dest.rename(stage)
                if backup:backup.rename(dest)
                raise
    return dict(done=True)



def inspect_item(item):
    import sys
    if str(G) not in sys.path:sys.path.insert(0,str(G))
    import inspector
    if item.startswith('local:'):
        n=item[6:]
        f=next((b/k/'SKILL.md' for k,_,b in names() if k==n and b!=ROOT/'.system'),None)
        require(f and f.stat().st_size<2_000_000,'未找到可检查的本地技能说明')
        data=f.read_bytes()
    elif item.startswith('url:'):
        import httpx
        m=re.fullmatch(r'url:https://github\.com/([\w.-]+/[\w.-]+)(?:/(?:tree|blob)/([\w.-]+)(?:/([\w./-]+))?)?/?',item)
        require(m and not any(v in ('.','..') for v in item.split('/')),'需要标准 GitHub 技能路径')
        repo,ref,path=m.groups()
        url='/'.join(filter(None,['https://raw.githubusercontent.com',repo,ref or 'HEAD',(path or '').removesuffix('SKILL.md').strip('/'),'SKILL.md']))
        data=bytearray()
        with httpx.stream('GET',url,timeout=9) as r:
            require(r.status_code==200,'未读取到技能说明，请检查仓库目录或网络')
            for chunk in r.iter_bytes():
                require(len(data)+len(chunk)<2_000_000,'说明过大')
                data.extend(chunk)
    else:
        require(item.startswith('tx:'),'未提供可核验的技能说明')
        data=download(item).get('SKILL.md')
        require(data,'没有根目录技能说明')
    md=data.decode('utf-8-sig')
    r=inspector.inspect_skill_markdown(md,name=field(md,'name') or 'Skill')
    return dict(score=r['score'],checks=r['checks'],grade=r['grade'],tokens=r['full_tokens'])

"""User-initiated Skill management for the local MCP App."""
import hashlib, io, json, re, secrets, time, tomllib, zipfile, os, tempfile, subprocess
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote

HOME=Path.home()
CODEX=HOME/'.codex'
ROOT=HOME/'.agents/skills'
GEM=HOME/'.gemini/config'
SIDE='Codex'
STORE=HOME/'.zh-assist/market/history'
G=Path(__file__).resolve().parent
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
    for base in (ROOT,CODEX/'skills',CODEX/'skills/.system',GEM/'skills'):
        for f in base.glob('*/SKILL.md'):
            yield f.parent.name,field(f.read_text('utf-8-sig',errors='replace'),'name'),base
def archive_directory(client,repo,branch,sub):
    buf=io.BytesIO()
    with client.stream('GET',f'https://codeload.github.com/{repo}/zip/{branch}') as r:
        r.raise_for_status()
        for part in r.iter_bytes():
            require(buf.tell()+len(part)<=12_000_000,'GitHub 接口限流，仓库超过备用下载上限')
            buf.write(part)
    with zipfile.ZipFile(buf) as z:
        entries=[(x.filename.partition('/')[2],x) for x in z.infolist() if not x.is_dir()]
        sub=choose([s for s,x in entries],repo,branch,sub)
        entries=[(s[len(sub):],x) for s,x in entries if s.startswith(sub)]
        require(0<len(entries)<=30 and sum(x.file_size for s,x in entries)<4_000_000,'目录为空或超过文件上限')
        require(len(set(s.casefold() for s,x in entries))==len(entries) and all((x.external_attr>>28)!=10 and s.lower().endswith(DOC+CODE) for s,x in entries),'目录有不支持的资源、链接或重名文件')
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
            item=re.sub(r'\.git/?$','',re.split('[?#]',item)[0])
            m=re.fullmatch(r'https://github\.com/([a-zA-Z0-9_-]+/[a-zA-Z0-9_.-]+)(?:/(?:tree|blob)/([\w.-]+)(?:/([\w./-]+))?)?/?',item.rstrip('/'))
            require(m and len(item)<=300 and not any(y in ('..','.') for y in item.split('/')),'请粘贴公开 GitHub 仓库、目录或 SKILL.md 链接')
            repo,ref,path=m.groups()
            branch=quote(ref or 'HEAD',safe='')
            sub=(path or '').removesuffix('SKILL.md').strip('/')
            sub=sub+'/' if sub else ''
        else:
            x=next((v for v in json.loads((G/'curated_skills.json').read_text('utf-8-sig')) if v['skill_dir']==item),None)
            require(x and re.fullmatch(r'[\w.-]+/[\w.-]+',x['repo']),'该项目没有独立技能目录，请查看来源')
            repo=x['repo'];branch=quote(x.get('branch') or 'main',safe='');sub=(x.get('subpath') or '').strip('/');sub=sub+'/' if sub else ''
        with httpx.Client(timeout=10) as c:
            r=c.get(f'https://api.github.com/repos/{repo}/git/trees/{branch}?recursive=1')
            if r.status_code in (403,429) and 'rate limit' in r.text.lower():
                return archive_directory(c,repo,branch,sub)
            r.raise_for_status();data=r.json()
            require(not data.get('truncated'),'仓库目录不完整，请使用独立来源')
            sub=choose([v['path'] for v in data['tree']],repo,branch,sub)
            entries=[v for v in data['tree'] if v['path'].startswith(sub) and v['type']!='tree']
            require(not data.get('truncated') and 0<len(entries)<=30 and sum(v.get('size',0) for v in entries)<4_000_000,'仓库过大或未找到完整目录，请查看来源')
            require(all(v['mode'] in ('100644','100755') and v['path'].lower().endswith(DOC+CODE) for v in entries),'含未支持的资源或链接，请检查来源目录')
            for v in entries:
                r=c.get('https://raw.githubusercontent.com/'+repo+'/'+data['sha']+'/'+quote(v['path']));r.raise_for_status()
                files[v['path'][len(sub):]]=r.content
    else:raise Conflict('来源不支持')
    return files
def review(files):
    seen=set()
    require(len(files)<=160 and sum(map(len,files.values()))<12000000,'超出审核容量')
    for path in files:
        require(path.casefold() not in seen and len(path)<180,'包内文件重名或路径过长')
        seen.add(path.casefold())
        for part in path.split('/'):
            require(re.fullmatch(r'[\w ()-][\w. ()-]*',part) and not part.endswith((' ','.')) and not Path(part).is_reserved(),'文件路径不合规')
        require(path.lower().endswith(DOC+CODE) and path.casefold().split('/')[0] not in ('agents','hooks'),'未支持的文件或外部配置 · '+path+'')
        if path.lower().endswith(CODE):
            require(path.startswith('scripts/') and path.count('/')==1,'脚本只允许放在 scripts 直属目录')
        files[path].decode('utf-8-sig')
    require('SKILL.md' in files and sum(x.lower().endswith('skill.md') for x in files)==1,'仅支持单个标准技能目录')
    md=files['SKILL.md'].decode('utf-8-sig')
    require(md.startswith('---') and '\n---' in md and field(md,'description'),'缺少技能元数据')
    name=field(md,'name');require(valid(name),'技能名不符合要求')
    return name,md
def prepare(action,item):
    pending.clear()
    rec=receipts()
    if action=='install':
        if item.startswith('url:'):item=re.split('[?#]',item)[0]
        origin=item;files=download(origin)
    else:
        require(valid(item) and item in rec,'仅允许管理本市场安装的技能')
        receipt=rec[item];origin=receipt['origin']
        if action=='restore':
            require(not receipt['active'],'已恢复')
            files=tree(STORE/item/receipt['hash'][:16])
            require(digest(files)==receipt['hash'],'归档已变动')
        else:
            require(action in ('update','remove','rollback') and receipt['active'],'无效操作')
            files=tree(ROOT/item)
            require(digest(files)==receipt['hash'],'本地内容已更改，保留原件')
            if action=='update':files=download(origin)
            if action=='rollback':
                old=previous(receipt,'hash')
                require(old and re.fullmatch('[a-f0-9]{64}',old),'没有可用的上版')
                files=tree(STORE/item/old[:16])
                require(digest(files)==old,'旧版本归档内容已变化')
    name,md=review(files);h=digest(files)
    if action=='install':
        require(not any(r['active'] and r['origin']==origin for r in rec.values()),'已有同源记录，请在共享管理中更新')
        require(name not in rec,'有管理记录，请从已安装页更新或恢复')
    else:require(name==item,'名称变化，已停止')
    if action in ('install','restore'):check_free(name)
    if action=='update':require(h!=rec[name]['hash'],'已是相同版本，无需更新')
    if str(G) not in __import__('sys').path:__import__('sys').path.insert(0,str(G))
    import inspector
    report=inspector.inspect_skill_markdown(md,name=name)
    if action!='remove':
        require(not re.search(r'(?im)^---\s*$[\s\S]*?^(?:hooks|allowed-tools|disable-model-invocation|context|agent):',md.split('\n---',1)[0]),'包含平台专属字段，请单端安装')
        require(report['grade']!='block','静态评估发现高风险特征，停止安装')
    scripts,info=analyze(files,inspector,name) if action!='remove' else ({},[])
    key=secrets.token_hex(20)
    pending[key]=(time.monotonic()+300,action,name,origin,files,rec.get(name))
    text='\n'.join(v.decode('utf8','replace') for v in files.values())
    flags=[title for title,pattern in [('外部链接','https?://'),('凭据或 API','token|api.key|密钥|授权'),('命令或脚本','powershell|bash|python|npm |curl |命令'),('文件操作','删除|覆盖|写入|上传|delete')] if re.search(pattern,text,re.I)]
    return dict(scripts=scripts,dependencies=info,ticket=key,name=name,origin=origin,hash=h,files=len(files),score=report['score'],tokens=report['full_tokens'],flags=flags,preview=md[:2400],grade=report['grade'],checks=report['checks'],paths=list(files))
def check_free(name):
    for f in (GEM/'plugins').glob('*/skills/*/SKILL.md'):
        require(name not in (f.parent.name.lower(),field(f.read_text('utf-8-sig',errors='replace'),'name').lower()),'反重力已有同名插件技能')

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
def apply(ticket,local=False):
    deadline,action,n,origin,files,prior=pending.pop(ticket)
    require(time.monotonic()<deadline,'预览已过期，请重新评估')
    h=digest(files);dest=ROOT/n
    require(not local or action=='remove','必须明确卸载范围')
    with lease():
        ROOT.mkdir(exist_ok=True,parents=True)
        private=(GEM if SIDE=='Codex' else CODEX)/'skills'
        if local:
            require(all(n not in (a.lower(),b.lower()) for a,b,base in names() if base!=ROOT),'已有同名个人技能')
            require(plain(private) and not (private/n).exists(),'另一端已有同名目录')
            private.mkdir(exist_ok=True)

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
            events=(prior or {}).get('events',[])+[dict(time=int(time.time()),by=SIDE,action='detach' if local else action,hash=h)]
            receipt.write_text(json.dumps(dict(origin=origin,hash=h,active=action!='remove',events=events)),encoding='utf8')
            if backup:
                require(digest(tree(dest))==prior['hash'],'原件变化')
                dest.rename(backup)
            placed=False
            try:
                if action!='remove':
                    stage.rename(dest);placed=True
                    require(digest(tree(dest))==h,'安装回读失败')
                if local:
                    dest=private/n
                    stage.rename(dest);placed=True
                    require(digest(tree(dest))==h,'另一端回读失败')
                receipt.replace(STORE/(n+'.json'))
            except Exception:
                if placed:dest.rename(stage)
                if backup:backup.rename(ROOT/n)
                raise
    return dict(done=True)




# 只管理由本市场创建、且仍与登记内容完全一致的 HTTPS 服务。
from urllib.parse import urlsplit
mcp_pending={}
def endpoint(u):
    p=urlsplit(u)
    require(re.fullmatch(r'https://[a-zA-Z0-9.-]+(?:/[a-zA-Z0-9_./~-]*)?',u) and '.' in p.hostname and not p.hostname.endswith(('.local','.localhost')) and not p.hostname[-1].isdigit() and '..' not in u and len(u)<250,'只支持公开 HTTPS 服务地址，不能含凭据、查询参数或端口')
    return u
def block(n,u):
    return ('\n# market-pair '+n+'\n[mcp_servers.'+n+']\nurl = '+json.dumps(u)+'\n').encode()
def plugin(n,u):
    return {'plugin.json':json.dumps(dict(name='pair-'+n,displayName=n,version='1.0.0',description='双平台市场 HTTPS MCP'),ensure_ascii=False).encode(),
            'mcp_config.json':json.dumps(dict(mcpServers={n:dict(serverUrl=u)})).encode()}
def atomic(path,data,old):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as tmp:
        tmp.write(data)
    f=Path(tmp.name)
    try:
        require(plain(path) and (path.read_bytes() if path.exists() else None)==old,'配置变化，已停止')
        f.replace(path)
    finally:f.unlink(missing_ok=True)
def services():
    return {f.stem:json.loads(f.read_bytes()) for f in (STORE/'_mcp').glob('*.json') if valid(f.stem)}
def service(action,n,u,prior,local=False):
    require(valid(n) and action in ('install','update','remove'),'无效服务名或操作')
    if action!='remove':endpoint(u)
    with lease():
        require(services().get(n)==prior,'登记已改变，请刷新')
        base=GEM/'plugins';target=base/('pair-'+n);cfg=CODEX/'config.toml'
        require(plain(target) and plain(base) and plain(cfg),'不处理链接配置')
        before=cfg.read_bytes();data=before
        current=tomllib.loads(before.decode('utf-8-sig')).get('mcp_servers',{})
        if action=='install':
            require(not (prior or {}).get('active') and not target.exists() and n not in current,'已存在同名服务')
            configs=[GEM/'mcp_config.json',*base.glob('*/mcp_config.json')]
            for f in configs:
                if not f.exists():continue
                servers=json.loads(f.read_text('utf-8-sig')).get('mcpServers',{})
                require(not any(k.lower()==n or v.get('serverUrl',v.get('url'))==u for k,v in servers.items()),'反重力已有同名或同地址服务')
            require(not any(k.lower()==n or v.get('url')==u for k,v in current.items()),'Codex 已有同名或同地址服务')
        else:
            require(prior and prior['active'],'服务未登记')
            old=endpoint(prior['url'])
            require(tree(target)==plugin(n,old) and current.get(n)==dict(url=old) and before.count(block(n,old))==1,'配置被单独修改，请人工核对')
            data=before.replace(block(n,old),b'')
        if action!='remove':data+=block(n,u)
        if action=='update':
            require(u!=old,'服务地址没有变化')
            require(not any(k!=n and v.get('url')==u for k,v in current.items()),'Codex 已登记该地址')
            for f in [GEM/'mcp_config.json',*base.glob('*/mcp_config.json')]:
                if f.exists() and f.parent!=target:
                    servers=json.loads(f.read_text('utf-8-sig')).get('mcpServers',{})
                    require(not any(v.get('serverUrl',v.get('url'))==u for v in servers.values()),'反重力已登记该地址')
        change_c=not local or SIDE=='Codex'
        change_g=not local or SIDE=='Gemini'
        if not change_c:data=before
        parsed=tomllib.loads(data.decode('utf-8-sig'))
        expected=tomllib.loads(before.decode('utf-8-sig'))
        if change_c:
            if action=='remove':del expected['mcp_servers'][n]
            else:expected.setdefault('mcp_servers',{})[n]={'url':u}
        if not expected.get('mcp_servers'):expected.pop('mcp_servers',None)
        if not parsed.get('mcp_servers'):parsed.pop('mcp_servers',None)
        require(parsed==expected,'配置上下文冲突')
        records=STORE/'_mcp';records.mkdir(parents=True,exist_ok=True)
        receipt=records/(n+'.json')
        events=(prior or {}).get('events',[])+[dict(time=int(time.time()),by=SIDE,action='detach' if local else action,url=u)]
        rec=json.dumps(dict(active=action!='remove',url=u,events=events)).encode()
        with tempfile.TemporaryDirectory(dir=STORE) as t:
            stage=Path(t)/'new';backup=Path(t)/'old'
            if action!='remove':
                stage.mkdir()
                for k,v in plugin(n,u).items():(stage/k).write_bytes(v)
            placed=False;written=False
            try:
                if change_g:
                    if action!='install':
                        require(tree(target)==plugin(n,old),'原件已变')
                        target.rename(backup)
                    if action!='remove':stage.rename(target);placed=True
                if change_c:atomic(cfg,data,before);written=True
                require(cfg.read_bytes()==data,'配置回读失败')
                if placed:require(tree(target)==plugin(n,u),'插件回读失败')
                atomic(receipt,rec,json.dumps(prior).encode() if prior else None)
            except Exception:
                if placed:target.rename(stage)
                if backup.exists():backup.rename(target)
                if written:atomic(cfg,before,data)
                raise
    return dict(done=True)

def dispatch(action,item):
    if action in ('verify','mcp-verify'):return verify(item,action=='mcp-verify')
    if action=='list':
        return dict(items=[dict(rollback=bool(previous(r,"url" if kind=="MCP" else "hash")),name=k,kind=kind,active=r['active'],status=(('仅保留反重力' if r['events'][-1]['by']=='Codex' else '仅保留 Codex') if r['events'][-1]['action']=='detach' else ('已移除' if kind=='MCP' and not r['active'] else '')),version=len(r['events']),by=r['events'][-1]['by'],url=r.get('url','')) for kind,coll in [('技能',receipts()),('MCP',services())] for k,r in coll.items()])
    if action in ('commit','commit-reviewed'):
        if item in pending:
            _,op,n,_,files,_=pending[item]
            if op!='remove' and any(k.lower().endswith(CODE) for k in files):
                require(action=='commit-reviewed','需逐个确认脚本源码')
        else:require(item in mcp_pending,'预览已失效，请重新检查')
        if item in mcp_pending:
            deadline,op,n,u,prior,local=mcp_pending.pop(item)
            require(time.monotonic()<deadline,'预览过期')
            return service(op,n,u,prior,local)
        return apply(item,item in detach)
    if action.startswith('mcp-'):
        op=action[4:];n,_,u=item.partition('|')
        if op=='rollback':
            require(valid(n),'名称无效')
            old=services().get(n)
            require(old and old['active'] and previous(old,'url'),'没有历史地址')
            u=previous(old,'url');op='update'
        require(valid(n) and op in ('install','update','remove','detach'),'服务标识须为小写英文、数字、下划线或短横线')
        prior=services().get(n)
        local=op=='detach'
        if local:op='remove'
        if op=='remove':u=(prior or {}).get('url','')
        endpoint(u)
        token=secrets.token_hex(20);mcp_pending.clear()
        mcp_pending[token]=(time.monotonic()+300,op,n,u,prior,local)
        return dict(ticket=token,name=n,origin=u)
    require(action in ('install','update','remove','detach','restore','rollback'),'未知操作')
    r=prepare('remove' if action=='detach' else action,item)
    detach.clear()
    if action=='detach':detach.add(r['ticket'])
    return r
detach=set()
def run(action,item):
    try:return dispatch(action,item)
    except SelectSkill as e:
        if action!='install':return dict(error='来源目录结构已改变，请核对原技能')
        return dict(choices=e.args[0],total=e.args[1])
    except UnicodeDecodeError:return dict(error='文件不是 UTF-8 文本，无法安全预览')
    except PermissionError:return dict(error='文件被占用或没有写入权限，请关闭占用程序后复检')
    except FileNotFoundError:return dict(error='缺少本地文件或历史归档，请核对安装记录')
    except Conflict as e:return dict(error=str(e))
    except Exception as e:
        status=getattr(getattr(e,'response',None),'status_code',None)
        if status:return dict(error=f'来源返回 HTTP {status}，请核对公开目录、分支或访问限制')
        if 'Timeout' in type(e).__name__ or 'Connect' in type(e).__name__:return dict(error='连接来源失败，请核对网络并稍后重试')
        return dict(error='操作未完成，请刷新并检查来源、权限或配置。'+type(e).__name__)


import shutil, ast, sys
DOC=('.md','.txt','.json','.csv','.tsv','.rst')
CODE=('.py','.js','.mjs')
class SelectSkill(Exception):pass
def choose(paths,repo,branch,sub):
    found=sorted(set(p for p in paths if p.startswith(sub) and p.split('/')[-1]=='SKILL.md'))
    require(found,'此目录没有 SKILL.md，请核对分支及目录')
    if len(found)==1:return found[0][:-8]
    opts=[]
    for p in found:
        if not re.fullmatch(r'[\w./-]+',p) or any(v in ('.','..','') for v in p.split('/')):continue
        if any(q!=p and q.startswith(p[:-8]) for q in found):continue
        url=f'url:https://github.com/{repo}/blob/{branch}/{p}'
        if len(url)<=304:opts.append(dict(path=p,origin=url))
    require(opts,'没有可独立安装的子目录，请核对来源')
    raise SelectSkill(opts[:100],len(opts))

def analyze(files,inspector,name):
    scripts={};deps=set();env=set();modules=set()
    for path,data in files.items():
        s=data.decode('utf-8-sig')
        require(inspector.inspect_skill_markdown(s,name=name)['grade']!='block','高风险文件，已停止安装 · '+path)
        env.update(re.findall(r'\b[A-Z][A-Z0-9_]{1,55}_(?:API_KEY|TOKEN|SECRET|URL|PASSWORD)\b',s))
        for cmd in ('python','node','npm','git','uv','npx','pip','pandoc','ffmpeg'):
            if re.search(r'(?i)(?<![\w.])'+cmd+r'(?:3)?\b',s):deps.add(cmd)
        if path.lower().endswith(CODE):
            require(len(data)<=48000 and len(scripts)<5,'脚本过多或过大，请人工审核')
            require(not re.search(r'[\u202a-\u202e\u2066-\u2069\x00]',s),'脚本含不可见控制字符')
            scripts[path]=s
            if path.lower().endswith('.py'):
                deps.add('python')
                try:t=ast.parse(s)
                except SyntaxError:raise Conflict('Python 语法错误 · '+path)
                for x in ast.walk(t):
                    if isinstance(x,ast.Import):modules.update(a.name.split('.')[0] for a in x.names)
                    if isinstance(x,ast.ImportFrom) and not x.level and x.module:modules.add(x.module.split('.')[0])
            else:deps.add('node')
        if path.lower().endswith('requirements.txt'):
            modules.update(re.findall(r'(?m)^([A-Za-z][\w.-]{0,70})',s))
        if path.lower().split('/')[-1]=='package.json':
            deps.update(['node','npm'])
            try:pkg=json.loads(s)
            except ValueError:raise Conflict('package.json 格式错误')
            require(isinstance(pkg,dict) and not pkg.get('scripts'),'含 npm 运行脚本，需单独审核')
            for k in list(pkg.get('dependencies') or {})[:30]:
                if re.fullmatch(r'[@\w./-]{1,70}',str(k)):deps.add('npm 包 '+k)
    info=[]
    for k in sorted(deps):
        if k.startswith('npm 包 '):info.append(k+' · 版本待核对');continue
        exe=shutil.which(k)
        info.append(k+(' · PATH 可见' if exe and 'windowsapps' not in exe.lower() else ' · 未确认可用'))
    for label,items in [('Python 导入或声明（未验证版本）',modules-set(sys.stdlib_module_names)),('可能需配置（仅列名称）',env)]:
        if items:info.append(label+' · '+'、'.join(sorted(items)[:40]))
    return scripts,info

def verify(n,mcp):
    require(valid(n),'无效名称')
    rec=(services() if mcp else receipts()).get(n)
    require(rec and rec['active'],'未找到启用记录')
    if mcp:
        u=rec['url']
        require(config().get('mcp_servers',{}).get(n)=={'url':u} and tree(GEM/'plugins'/('pair-'+n))==plugin(n,u),'双端配置与登记不一致，请保留本地改动并核对')
        return dict(message='双端配置一致，尚未测试远程连接')
    files=tree(ROOT/n)
    require(digest(files)==rec['hash'] and review(files)[0]==n,'内容与登记不一致，请先备份并核对本地修改')
    return dict(message='共享文件、技能名与登记摘要一致，加载状态需在新会话核对')

def previous(r,key):
    return next((e[key] for e in reversed(r['events']) if e.get(key) and e[key]!=r[key]),None)

"""Local stdio MCP App. App-only skill management."""
import time,base64,json,logging,sys
from pathlib import Path
from urllib.parse import urlsplit,quote
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import manage

PAIR_DIR=Path.home()/'.zh-assist/market'
def pair_run(action,item):
    sys.path.insert(0,str(Path(__file__).resolve().parent/'server'))
    import market_pair
    market_pair.SIDE='Codex'
    return market_pair.run(action,item)
G=Path(__file__).resolve().parent/'server'
URI='ui://cn-market-ui/catalog-v7.html'
ICON='data:image/svg+xml;base64,'+base64.b64encode((HERE/'market.svg').read_bytes()).decode()
ICONS=[dict(src=ICON,mimeType='image/svg+xml')]
TITLE='LexForge · 中文法律插件市场'
SOURCES=['tencent','skillsmp','skills_sh','github','official','cline','modelscope']
logging.disable(logging.CRITICAL)
sys.stdin.reconfigure(encoding='utf-8')
sys.stdout.reconfigure(encoding='utf-8')
def row(x,typ):
    link=next((x[k] for k in ('github_url','modelscope_url','website_url','apply_url','url') if isinstance(x.get(k),str) and x[k].startswith('https://')), '')
    if link and (not urlsplit(link).hostname or '@' in urlsplit(link).netloc):link=''
    return dict(tags=[str(v)[:30] for v in (x.get("tags") or [])[:4]] if isinstance(x.get("tags"),list) else [],author=str(x.get("author") or x.get("ownerName") or "")[:70],**{key:int(str(x[key]).replace(',','')) for key in ('downloads','stars','installs') if str(x.get(key)).replace(',','').isascii() and str(x.get(key)).replace(',','').isdigit() and len(str(x[key]))<17},
        transport=str(x.get('transport_hint') or x.get('transport') or '')[:30],runtime=str(x.get('runtime_need') or '')[:40],name=str(x.get('name') or x.get('slug') or x.get('id'))[:120],
        type=typ,group={'legal':'法律','docs':'文档','office':'办公','diligence':'企业','search':'检索','writing':'写作'}.get(x.get('category'),'其他'),
        desc=str(x.get('description_zh') or x.get('description') or x.get('subtitle') or '')[:750],
        id=str(x.get('skill_dir') or x.get('slug') or x.get('id') or '')[:140],url=link[:750],
        hint=str(x.get('auth_hint') or x.get('badge') or x.get('version') or '')[:160])
def local():
    rows=[row(x,t) for file,t in [('curated_skills.json','技能'),('curated.json','MCP')] for x in json.loads((G/file).read_text('utf-8-sig'))]
    catalog={v['id']:v for v in json.loads((G/'curated.json').read_text('utf-8-sig'))}
    for x in rows:
        if x['type']=='MCP':
            info=catalog.get(x['id'],{})
            cfg=info.get('fallback_config') or {}
            x['serverKey']=cfg.get('server_key','')
            u=urlsplit(cfg.get('server_url') or '')
            if u.scheme=='https' and u.netloc in ('api.law-star.com','mcp.fatianshi.cn','mcp.tianyancha.com'):
                x['endpointHost']=u.hostname
    return rows
async def online(source,q,page=1):
    if type(page)!=int or not 1<=page<=50:raise ValueError()
    if source not in SOURCES or not isinstance(q,str) or len(q)>80 or (not q.strip() and source!="tencent"):raise ValueError()
    if source=='tencent':
        import httpx
        async with httpx.AsyncClient(timeout=14) as client:
            r=await client.get('https://api.skillhub.cn/api/skills',params=dict(keyword=q,page=page,pageSize=16,sortBy='score' if q else 'downloads',order='desc'))
            r.raise_for_status()
            return [row(dict(x,url='https://skillhub.cn/skills/'+quote(x['slug'],safe='')),'技能') for x in r.json()['data']['skills'][:16]]
    if str(G) not in sys.path:sys.path.insert(0,str(G))
    import server as s
    if source in ('skillsmp','skills_sh'):r=await s.market_search_skills(source=source,query=q,page=page,limit=16)
    elif source=='modelscope':r=await s.market_search_modelscope(query=q,page=page,page_size=16)
    else:r=await s.market_search_registry(source=source,query=q,page=page,limit=16)
    if r.is_error or not r.structured_content.get('ok'):raise ValueError()
    rows=[row(x,'技能' if source.startswith('skills') else 'MCP') for x in r.structured_content['items'][:16]]
    for x in rows:
        if source=='skills_sh':x.pop('stars',None)
        if source=='skillsmp' and not x.get('installs'):x.pop('installs',None)
    return rows
cache={}
def lookup(a):
    key=(a['source'],a['query'],a.get('page',1))
    hit=cache.get(key)
    if hit and time.monotonic()-hit[0]<300:return hit[1]
    import asyncio
    result=asyncio.run(asyncio.wait_for(online(*key),24))
    if len(cache)>=48:cache.pop(next(iter(cache)))
    cache[key]=(time.monotonic(),result)
    return result

def resource():
    try:inv=json.dumps(manage.inventory(),ensure_ascii=False).replace('<',r'\u003c')
    except Exception:inv='null'
    data=json.dumps(local(),ensure_ascii=False).replace('<',r'\u003c')
    return (HERE/'catalog.html').read_text('utf-8-sig').replace('__ICON__',ICON).replace('__INVENTORY__',inv).replace('__DATA__',data)
META={'ui':{'resourceUri':URI,'visibility':['app']},'openai/ui':{'entrypoints':[{'type':'global'}]}}
MIME='text/html;profile=mcp-app'
TOOLS=[dict(name='browse',title=TITLE,description='打开LexForge · 中文法律插件市场',icons=ICONS,inputSchema={'type':'object','properties':{},'additionalProperties':False},annotations={'readOnlyHint':True,'openWorldHint':False},_meta=META),
dict(name='search_market',title='在线搜索',description='根据用户选择的公开来源检索工具',inputSchema={'type':'object','properties':{'source':{'type':'string','enum':SOURCES},'page':{'type':'integer','minimum':1,'maximum':50},'query':{'type':'string','minLength':0,'maxLength':80}},'required':['source','query'],'additionalProperties':False},annotations={'readOnlyHint':True,'openWorldHint':True},_meta={'ui':{'visibility':['app']}})]
for name,title,props in [('market_pair','双平台安装管理',['action','item']),('inventory','读取本地清单',[]),('review_skill','评估技能',['action','item']),('apply_skill','确认技能变更',['ticket'])]:
    TOOLS.append(dict(name=name,title=title,description=title,inputSchema=dict(type='object',properties={k:dict(type='string') for k in props},required=props,additionalProperties=False),annotations=dict(readOnlyHint=name not in ('market_pair','apply_skill'),destructiveHint=name in ('market_pair','apply_skill'),openWorldHint=name in ('market_pair','review_skill')),_meta={'ui':{'visibility':['app']}}))
prefs_tool = dict(name='lex_preferences', title='界面偏好',
    description='仅供面板保存非敏感显示选项',
    inputSchema=dict(type='object',properties={'payload':{'type':'string'}},additionalProperties=False),
    _meta={'ui':{'visibility':['app']}})


def pref_result(params):
    folder = str(Path(__file__).resolve().parent / 'server')
    if folder not in sys.path:
        sys.path.insert(0, folder)
    from lexprefs import preferences
    result = preferences('Codex', (params.get('arguments') or {}).get('payload',''))
    return dict(content=[dict(type='text', text=result.get('error','完成'))],structuredContent=result)


def handle(m,p):
    if m=='initialize':return dict(protocolVersion=p.get('protocolVersion','2025-06-18'),capabilities={'tools':{},'resources':{}},serverInfo=dict(name='cn-market-ui',version='0.5.0-beta.1',title=TITLE,icons=ICONS))
    if m=='ping':return {}
    if m=='tools/call' and p.get('name')=='lex_preferences':return pref_result(p)
    if m=='tools/list':return dict(tools=TOOLS+[prefs_tool])
    if m=='resources/list':return dict(resources=[dict(uri=URI,name=TITLE,mimeType=MIME)])
    if m=='resources/templates/list':return dict(resourceTemplates=[])
    if m=='resources/read' and p.get('uri')==URI:return dict(contents=[dict(uri=URI,mimeType=MIME,text=resource(),_meta={'ui':{'prefersBorder':False}})])
    if m=='tools/call':
        try:
            a=p.get('arguments') or {}
            if p['name']=='browse' and not a:return dict(content=[dict(type='text',text=TITLE)],structuredContent={'ready':True})
            if p['name'] in ('market_pair','inventory','review_skill','apply_skill'):
                try:
                    if p['name']=='market_pair':data=pair_run(a['action'],a['item'])
                    elif p['name']=='inventory':data={'items':manage.inventory()}
                    elif p['name']=='review_skill':data=manage.prepare(a['action'],a['item'])
                    else:data=manage.apply(a['ticket'])
                    return dict(content=[dict(type='text',text='完成')],structuredContent=data)
                except manage.Conflict as e:msg=str(e)
                except PermissionError:msg='系统未授予目录写入权限，请核对后刷新。'
                except Exception as e:msg='未完成，请刷新后重试。'+type(e).__name__
                return dict(isError=True,content=[dict(type='text',text=msg)])
            if p['name']!='search_market' :raise ValueError()
            rows=lookup(a)
            return dict(content=[dict(type='text',text=f'找到 {len(rows)} 项')],structuredContent={'items':rows})
        except Exception:return dict(isError=True,content=[dict(type='text',text='该来源未能完成查询，请更换来源或稍后重试。')])
    raise KeyError()
if __name__=='__main__':
    for line in sys.stdin:
        reply={'jsonrpc':'2.0','id':None}
        try:
            req=json.loads(line)
            if 'id' not in req:continue
            reply['id']=req['id']
            reply['result']=handle(req['method'],req.get('params') or {})
        except Exception as e:reply['error']={'code':-32601 if isinstance(e,KeyError) else -32603,'message':'Unavailable'}
        print(json.dumps(reply,ensure_ascii=False),flush=True)

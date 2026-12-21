from pathlib import Path
import ast, json, tempfile, sys, importlib.util
root = Path(__file__).resolve().parents[1]
for p in root.rglob("*"):
    if not p.is_file() or any(x in p.parts for x in (".git",".venv","__pycache__")):
        continue
    if p.suffix == ".py":
        ast.parse(p.read_text("utf8"))
    if p.suffix == ".json":
        json.loads(p.read_text("utf8"))
    assert p.name not in {"user_store.json","hooks.json",".mcp.json","mcp_config.json"}
spec = importlib.util.spec_from_file_location("installer", root/"install.py")
i = importlib.util.module_from_spec(spec)
spec.loader.exec_module(i)
with tempfile.TemporaryDirectory() as td:
    i.HOME = Path(td)
    i.BASE = i.HOME/".zh-assist"
    i.run = lambda *args: None
    i.sync = lambda *args: None
    i.sdk = lambda: b"test"
    for target in ["Codex","Antigravity"]:
        i.main(target)
        try:
            i.main(target)
        except SystemExit:
            pass
        else:
            raise AssertionError("overwrite")
        dest = i.destination(target)
        marker = dest/'.zh-assist-install'
        marker.write_text('other')
        try:
            i.main(target, upgrade=True)
        except SystemExit:
            pass
        else:
            raise AssertionError("foreign install")
        marker.write_text(i.NAME)
        if target == 'Codex':
            log = []
            def fail(*args):
                if args[0] == 'uv': return
                log.append(args)
                if args[:3] == ('codex','plugin','add') and len(log)==4:
                    raise RuntimeError('mock plugin failure')
            i.run = fail
            (dest/'sentinel').touch()
            try:
                i.main(target,upgrade=True)
            except RuntimeError:
                pass
            else:
                raise AssertionError('failure was not triggered')
            assert (dest/'sentinel').exists() and i.managed(dest)
            assert len(log)==7 and log[-1]==log[3]
            i.run = lambda *args: None
        elif i.AG != 'quick-commands':
            (dest/'data/sample').write_text('test')
        i.main(target,upgrade=True)
        if target == 'Antigravity' and i.AG != 'quick-commands':
            assert (dest/'data/sample').read_text()=='test'
        i.main(target,True)
    spec = importlib.util.spec_from_file_location('prefs',root/'antigravity'/i.AG/'server/lexprefs.py')
    p = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(p)
    p.ROOT = i.HOME/'settings'
    def patch(rev,values):
        return p.preferences('Codex',json.dumps(dict(rev=rev,values=values)))
    values = {'density':'compact'} if p.PRODUCT=='sidebar' else {'stars':['sample']}
    assert not patch('',{'query':'test'})['ok']
    v1 = patch('',values)
    assert v1['ok'] and patch('',values)['conflict']
    assert p.preferences('Antigravity')['values']=={}
    assert patch(v1['rev'],values)['ok']
    path = p.ROOT/(p.PRODUCT+'-Codex.json')
    path.write_text('{')
    result = p.preferences('Codex')
    assert result['restored'] and result['values']==values
    path.write_text('{"version":2}')
    assert not p.preferences('Codex')['ok'] and json.loads(path.read_text())['version']==2

print("OK")

html = [p.read_text('utf8') for p in root.rglob('*.html') if '.venv' not in p.parts]
assert len(html) == 2
assert all('mlStrict' in t and 'mlSignals' in t and 'LexForge' in t for t in html)
if i.AG == 'quick-commands':
    from collections import Counter
    rows = json.loads((root/'antigravity'/i.AG/'server/presets.json').read_text('utf8'))
    assert len(rows) == len({x['id'] for x in rows}) == 54
    assert sorted(Counter(x['group'] for x in rows).values()) == [6]*9
    assert all('不编造引文' in x['template'] for x in rows)
else:
    assert all(t.count('data-ml-site="https://') == 10 for t in html)
print('LexForge checks OK')

assert all('lexTask' in t for t in html)

import re
catalog = root/'antigravity'/i.AG/'server'
entries = [x for f in ['curated.json','curated_skills.json'] for x in json.loads((catalog/f).read_text('utf8'))]
ids = {x.get('skill_dir') or x['id'] for x in entries}
assert len(ids)==26
for page in html:
    tasks=json.JSONDecoder().raw_decode(page.split('const lexTasks=',1)[1])[0]
    assert len(tasks)==6 and {k for group in tasks.values() for k in group}==ids
for x in entries:
    if x.get('skill_dir') in ('legal-writing','legal-risk-assessment','chinese-writing'):
        assert x['subpath'] and x['github_url'].endswith('/tree/'+x['branch']+'/'+x['subpath'])

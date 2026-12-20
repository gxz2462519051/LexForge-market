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
    for target in ["Codex","Antigravity"] + (["Titles"] if i.AG=="quick-commands" else []):
        i.main(target)
        try:
            i.main(target)
        except SystemExit:
            pass
        else:
            raise AssertionError("overwrite")
        i.main(target,True)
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

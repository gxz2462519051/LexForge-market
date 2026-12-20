"""Windows installer for independent, user-local plugin copies."""
from pathlib import Path
import json, hashlib, sys, shutil, subprocess, tarfile, io, urllib.request, uuid

NAME, AG, CX = 'zh-assist-market', 'cn-plugin-market', 'cn-market-ui'
ROOT = Path(__file__).resolve().parent
HOME = Path.home()
BASE = HOME / '.zh-assist'
TITLE = 'cn-sidebar-titles'


def save(path, obj):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf8')


def sdk():
    url = 'https://registry.npmjs.org/@modelcontextprotocol/ext-apps/-/ext-apps-2.2.0.tgz'
    with urllib.request.urlopen(url, timeout=60) as response:
        return unpack(response.read())


def unpack(data):
    if hashlib.sha256(data).hexdigest() != 'ef9021ec62b4c7133e75c36d670b699a84bb30935dff02d75dcd8ce5644f3987':
        raise ValueError('SDK 校验失败')
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as tar:
        return tar.extractfile('package/dist/src/app-with-deps.js').read()


def run(*args):
    subprocess.run(args, check=True)


def main(target, remove=False):
    if target not in ('Codex', 'Antigravity', 'Titles') or (target == 'Titles' and AG != 'quick-commands'):
        raise SystemExit('该项目不支持这个目标')
    cx = target == 'Codex'
    key = TITLE if target == 'Titles' else AG
    dest = BASE / NAME if cx else HOME / '.gemini/config/plugins' / key
    marker = dest / '.zh-assist-install'
    if remove:
        if marker.read_text('utf8') != NAME or dest.is_symlink() or dest.is_junction():
            raise SystemExit('安装标记不匹配')
        if cx:
            run('codex', 'plugin', 'remove', CX+'@'+NAME)
            run('codex', 'plugin', 'marketplace', 'remove', NAME)
        backup = BASE / 'backups' / (dest.name+'-'+uuid.uuid4().hex)
        backup.parent.mkdir(exist_ok=True, parents=True)
        dest.rename(backup)
        print('已停用，备份位于', backup)
        return
    if dest.exists():
        raise SystemExit('目录已存在，已停止以免覆盖 '+str(dest))
    source = ROOT / 'antigravity' / key
    root = dest / 'plugins' / CX if cx else dest
    skip = shutil.ignore_patterns('.venv','__pycache__','data','*.log','.env','.mcp.json','mcp_config.json','hooks.json')
    if key == TITLE:
        shutil.copytree(source, root, ignore=skip)
        cmd = subprocess.list2cmdline([sys.executable, str(root/'scripts/ensure_cn_title.py'), '--hook'])
        save(root/'hooks.json', {'cn-sidebar-title-guard':{'Stop':[dict(type='command', command=cmd, timeout=8)]}})
    else:
        js = None if cx else sdk()
        server = root/'server'
        env = BASE / 'envs' / NAME / target
        if not env.exists():
            run('uv','venv','--python','3.12',str(env))
        exe = env/'Scripts/python.exe'
        sync(source/'server', env)
        if cx:
            shutil.copytree(ROOT/'codex'/CX, root, ignore=skip)
            shutil.copytree(source/'server', server, ignore=skip)
            entry = root / ('tray.py' if AG == 'quick-commands' else 'market_app.py')
            save(root/'.mcp.json',dict(mcpServers={CX:dict(command=str(exe),args=['-I','-B','-X','utf8',str(entry)])}))
            save(dest/'.agents/plugins/marketplace.json',dict(name=NAME,plugins=[dict(name=CX,source=dict(source='local',path='./plugins/'+CX),policy=dict(installation='AVAILABLE',authentication='ON_INSTALL'),category='Productivity')]))
        else:
            shutil.copytree(source, root, ignore=skip)
            (server/'ui/app-with-deps.js').write_bytes(js)
            data = BASE/'sidebar' if AG=='quick-commands' else root/'data'
            data.mkdir(exist_ok=True, parents=True)
            service = 'dock' if AG=='quick-commands' else 'market'
            save(root/'mcp_config.json',dict(mcpServers={service:dict(command=str(exe),args=['-B',str(server/'server.py'),'--data-dir',str(data)])}))
    marker.write_text(NAME,encoding='utf8')
    if cx:
        run('codex','plugin','marketplace','add',str(dest))
        run('codex','plugin','add',CX+'@'+NAME)
    print('安装完成，请重启宿主并检查插件列表')


def sync(project, env):
    import os
    subprocess.run(['uv','sync','--frozen','--no-dev','--project',str(project)],
                   env=dict(os.environ, UV_PROJECT_ENVIRONMENT=str(env)), check=True)


if __name__ == '__main__':
    main(sys.argv[1], '--remove' in sys.argv)

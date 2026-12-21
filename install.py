"""Windows installer for independent, user-local plugin copies."""
from pathlib import Path
import json, hashlib, sys, shutil, subprocess, tarfile, io, urllib.request, uuid

NAME, AG, CX = 'zh-assist-market', 'cn-plugin-market', 'cn-market-ui'
ROOT = Path(__file__).resolve().parent
HOME = Path.home()
BASE = HOME / '.zh-assist'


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


def destination(target):
    if target not in ('Codex', 'Antigravity'):
        raise SystemExit('目标必须是 Codex 或 Antigravity')
    return BASE / NAME if target == 'Codex' else HOME / '.gemini/config/plugins' / AG


def linked(p):
    return p.is_symlink() or getattr(p, 'is_junction', lambda: False)()


def managed(dest):
    marker = dest / '.zh-assist-install'
    return (not linked(dest) and marker.is_file() and not linked(marker)
            and marker.read_text('utf8') == NAME)


def diagnose(target):
    dest = destination(target)
    cx = target == 'Codex'
    root = dest / 'plugins' / CX if cx else dest
    print('组件', NAME, '·', target)
    print('Python', sys.version.split()[0], '· uv', '可用' if shutil.which('uv') else '缺失')
    if cx:
        print('Codex CLI', '可用' if shutil.which('codex') else '未找到')
    if not dest.exists():
        print('尚未安装')
        return
    if not managed(dest):
        print('检测到非本安装器管理的目录，不会修改')
        return
    meta = root / ('.codex-plugin/plugin.json' if cx else 'plugin.json')
    print('安装版本', json.loads(meta.read_text('utf8')).get('version', '未知'))
    config = root / ('.mcp.json' if cx else 'mcp_config.json')
    server = next(iter(json.loads(config.read_text('utf8'))['mcpServers'].values()))
    print('运行环境', '已找到' if Path(server['command']).is_file() else '需修复')
    print('服务入口', '已找到' if any(str(x).endswith('.py') and Path(x).is_file()
                                      for x in server['args']) else '需修复')
    print('设置模块', '已找到' if (root/'server/lexprefs.py').is_file() else '未找到')


def prepare(target, dest, stage, env):
    cx = target == 'Codex'
    source = ROOT / 'antigravity' / AG
    root = stage / 'plugins' / CX if cx else stage
    final = dest / 'plugins' / CX if cx else dest
    skip = shutil.ignore_patterns('.venv','__pycache__','data','*.log','.env*','.mcp.json','mcp_config.json','hooks.json')
    js = None if cx else sdk()
    run('uv','venv','--python','3.12',str(env))
    exe = env/'Scripts/python.exe'
    sync(source/'server', env)
    if cx:
        shutil.copytree(ROOT/'codex'/CX, root, ignore=skip)
        shutil.copytree(source/'server', root/'server', ignore=skip)
        entry = final / ('tray.py' if AG == 'quick-commands' else 'market_app.py')
        save(root/'.mcp.json',dict(mcpServers={CX:dict(command=str(exe),args=['-I','-B','-X','utf8',str(entry)])}))
        save(stage/'.agents/plugins/marketplace.json',dict(name=NAME,plugins=[dict(name=CX,source=dict(source='local',path='./plugins/'+CX),policy=dict(installation='AVAILABLE',authentication='ON_INSTALL'),category='Productivity')]))
    else:
        shutil.copytree(source, root, ignore=skip)
        (root/'server/ui/app-with-deps.js').write_bytes(js)
        data = BASE/'sidebar' if AG=='quick-commands' else dest/'data'
        if AG == 'quick-commands':
            data.mkdir(exist_ok=True, parents=True)
        elif (dest/'data').exists():
            old = dest/'data'
            if linked(old) or any(linked(f) for f in old.rglob('*')):
                raise ValueError('数据目录包含链接，请手动备份检查')
            shutil.copytree(old, root/'data')
        else:
            (root/'data').mkdir()
        service = 'dock' if AG=='quick-commands' else 'market'
        save(root/'mcp_config.json',dict(mcpServers={service:dict(command=str(exe),
            args=['-B',str(dest/'server/server.py'),'--data-dir',str(data)])}))
    (stage/'.zh-assist-install').write_text(NAME,encoding='utf8')


def main(target, remove=False, upgrade=False):
    destination(target)
    if linked(BASE):
        raise SystemExit('安装目录为链接')
    BASE.mkdir(exist_ok=True,parents=True)
    lock = BASE/(NAME+'-'+target+'.install.lock')
    if linked(lock):
        raise SystemExit('锁文件为链接')
    with lock.open('a+b') as stream:
        stream.seek(0)
        if sys.platform == 'win32':
            import msvcrt
            msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
        transaction(target, remove, upgrade)


def transaction(target, remove, upgrade):
    from contextlib import ExitStack
    dest = destination(target)
    if remove and upgrade:
        raise SystemExit('不能同时卸载和升级')
    if any(linked(p) for p in (dest, *dest.parents, BASE, BASE/'backups', BASE/'staging', BASE/'envs', BASE/'envs'/NAME)):
        raise SystemExit('检测到目录链接，停止修改')
    if remove or upgrade:
        if not managed(dest):
            raise SystemExit('安装标记不匹配，已停止')
    elif dest.exists():
        raise SystemExit('已有安装，请选择升级或修复')
    cx = target == 'Codex'
    uid = uuid.uuid4().hex
    backup = BASE/'backups'/(dest.name+'-'+uid)
    backup.parent.mkdir(parents=True, exist_ok=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    stage = BASE/'staging'/uid
    env = BASE/'envs'/NAME/(target+'-'+uid)
    env.parent.mkdir(parents=True,exist_ok=True)
    if not remove:
        prepare(target, dest, stage, env)
    # Each completed operation registers its inverse before moving on.
    # Staging, failed installs and old environments remain available for recovery.
    def plugin(*args):
        run('codex','plugin',*args)
    with ExitStack() as undo:
        if remove or upgrade:
            if not managed(dest):
                raise SystemExit('安装状态已变化')
            if cx:
                plugin('remove',CX+'@'+NAME)
                undo.callback(plugin,'add',CX+'@'+NAME)
                plugin('marketplace','remove',NAME)
                undo.callback(plugin,'marketplace','add',str(dest))
            dest.rename(backup)
            undo.callback(backup.rename,dest)
        if not remove:
            if dest.exists() or linked(dest):
                raise SystemExit('目标已变化，停止安装')
            stage.rename(dest)
            undo.callback(dest.rename,stage)
            if cx:
                plugin('marketplace','add',str(dest))
                undo.callback(plugin,'marketplace','remove',NAME)
                plugin('add',CX+'@'+NAME)
        undo.pop_all()
    if remove or upgrade:
        print('旧版已归档至 ~/.zh-assist/backups/'+backup.name)
    print('已停用' if remove else '安装完成，请重启宿主并运行检查')


def sync(project, env):
    import os
    subprocess.run(['uv','sync','--frozen','--no-dev','--project',str(project)],
                   env=dict(os.environ, UV_PROJECT_ENVIRONMENT=str(env)), check=True)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('target', choices=['Codex','Antigravity'])
    actions = parser.add_mutually_exclusive_group()
    for name in ('upgrade','remove','check'):
        actions.add_argument('--'+name,action='store_true')
    args = parser.parse_args()
    if args.check:
        diagnose(args.target)
    else:
        main(args.target, args.remove, args.upgrade)

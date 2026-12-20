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

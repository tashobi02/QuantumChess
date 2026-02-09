import importlib, sys
sys.path.insert(0, r'C:\Users\User\Desktop\QuantumChess')
mod = importlib.import_module('server')
print(mod.app.url_map)
for r in mod.app.url_map.iter_rules():
    print(r, list(r.methods))

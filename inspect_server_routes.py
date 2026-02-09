import sys
sys.path.insert(0, r'C:\Users\User\Desktop\QuantumChess')
import importlib
mod = importlib.import_module('server')
print('routes:')
for r in mod.app.url_map.iter_rules():
    print(r, list(r.methods))

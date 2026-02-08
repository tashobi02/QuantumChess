import importlib
try:
    m = importlib.import_module('quantum_chess')
    print('OK', m.__file__)
except Exception as e:
    print('ERROR', e)

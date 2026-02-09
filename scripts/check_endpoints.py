#!/usr/bin/env python3
import json
import sys
import urllib.request
import urllib.error

BASE = 'http://127.0.0.1:5000'

def get(path):
    url = BASE + path
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            data = r.read().decode()
            print(f'GET {path} ->', r.getcode())
            print(data[:1000])
    except Exception as e:
        print(f'GET {path} failed:', e)

def post_json(path, obj):
    url = BASE + path
    data = json.dumps(obj).encode()
    req = urllib.request.Request(url, data=data, headers={'Content-Type':'application/json'}, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            resp = r.read().decode()
            print(f'POST {path} ->', r.getcode())
            print(resp[:2000])
    except urllib.error.HTTPError as e:
        print(f'POST {path} -> HTTP', e.code)
        try:
            print(e.read().decode()[:2000])
        except Exception:
            pass
    except Exception as e:
        print(f'POST {path} failed:', e)

def main():
    get('/state')
    post_json('/move', {'from':'e2','to':'e4'})
    get('/state')
    post_json('/reset', {})
    get('/state')

if __name__ == '__main__':
    main()

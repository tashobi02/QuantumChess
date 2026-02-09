import urllib.request, json
req = urllib.request.Request('http://127.0.0.1:5000/move', data=json.dumps({"from":"e2","to":"e4"}).encode(), headers={'Content-Type':'application/json'})
print(json.loads(urllib.request.urlopen(req).read().decode()))

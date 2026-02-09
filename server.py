from flask import Flask, request, jsonify
try:
    from flask_cors import CORS
    _HAS_CORS = True
except Exception:
    _HAS_CORS = False
from quantum_chess import api

app = Flask(__name__)
if _HAS_CORS:
    CORS(app)


@app.route('/move', methods=['GET', 'POST'])
def move():
    # Convenience: allow GET for quick browser testing via query params
    if request.method == 'GET':
        frm = request.args.get('from')
        to = request.args.get('to')
    else:
        data = request.get_json(force=True)
        frm = data.get('from')
        to = data.get('to')

    if not frm or not to:
        return jsonify({
            'error': 'missing from/to',
            'usage': "POST JSON {'from':'e2','to':'e4'} or GET /move?from=e2&to=e4"
        }), 400

    # apply_move handles engine-level assertions; Flask doesn't re-validate chess rules
    res = api.apply_move(frm, to)

    state = api.get_board_state()
    return jsonify({'result': res, 'state': state})


@app.route('/', methods=['GET'])
def health():
    return jsonify({'status': 'ok'})


@app.route('/state', methods=['GET'])
def state():
    state = api.get_board_state()
    return jsonify({'state': state})


if __name__ == '__main__':
    app.run(host='127.0.0.1', port=5000)

from flask import Flask, request, jsonify, send_from_directory, redirect
try:
    from flask_cors import CORS
    _HAS_CORS = True
except Exception:
    _HAS_CORS = False
from quantum_chess import api
import os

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
def root():
    # Redirect to UI for convenience
    return redirect('/ui')


@app.route('/health', methods=['GET'])
def health():
    return jsonify({'status': 'ok'})


@app.route('/state', methods=['GET'])
def state():
    state = api.get_board_state()
    return jsonify({'state': state})


@app.route('/ui', methods=['GET'])
def ui():
    # serve the minimal chessground frontend from absolute static folder
    static_dir = os.path.join(os.path.dirname(__file__), 'static')
    return send_from_directory(static_dir, 'index.html')


@app.route('/reset', methods=['POST', 'GET'])
def reset():
    # reset the shared board to initial position
    state = api.reset_board()
    return jsonify({'state': state})


if __name__ == '__main__':
    app.run(host='127.0.0.1', port=5000)

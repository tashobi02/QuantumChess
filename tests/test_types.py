from quantum_chess.types import PieceState, BoardSnapshot


def test_piece_state_and_snapshot():
    ps = PieceState(id="p1", piece_type="knight", color="white", distribution={"b1": 1.0})
    assert ps.id == "p1"
    assert ps.piece_type == "knight"
    assert ps.distribution.get("b1") == 1.0

    snap = BoardSnapshot(pieces={"p1": {"piece_type": "knight", "color": "white"}})
    assert "p1" in snap.pieces

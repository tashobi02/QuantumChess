from quantum_chess.board import Board


def test_make_undo_restore():
    b = Board()
    # snapshot a few squares
    before = {sq: (b.get_piece(sq).piece_type if b.get_piece(sq) else None) for sq in ['e2', 'e4', 'e7', 'e8']}

    undo = b.make_move('e2', 'e4')
    # after move, e4 should have a pawn
    assert b.get_piece('e4') is not None and b.get_piece('e4').piece_type == 'pawn'

    b.undo_move(undo)
    after = {sq: (b.get_piece(sq).piece_type if b.get_piece(sq) else None) for sq in ['e2', 'e4', 'e7', 'e8']}
    assert before == after

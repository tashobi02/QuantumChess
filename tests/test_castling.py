from quantum_chess.board import Board


def test_kingside_castling():
    b = Board()
    # clear squares between king and rook for white
    b.set_piece('f1', None)
    b.set_piece('g1', None)
    king = b.get_piece('e1')
    assert king and king.piece_type == 'king'
    # ensure rook exists and hasn't moved
    assert b.get_piece('h1') is not None
    # perform castling move
    assert ('e1', 'g1') in b.generate_pseudo_legal_moves('e1')
    rec = b.move('e1', 'g1')
    # king should now be on g1 and rook on f1
    assert b.get_piece('g1') is not None and b.get_piece('g1').piece_type == 'king'
    assert b.get_piece('f1') is not None and b.get_piece('f1').piece_type == 'rook'
    assert rec['special'] == 'castling'

from quantum_chess.board import Board


def test_black_kingside_castling():
    b = Board()
    # clear black kingside squares and set turn to black
    b.set_piece('f8', None)
    b.set_piece('g8', None)
    b.turn = 'black'
    # ensure castling move is present and works
    legal = b.generate_all_legal_moves('black')
    assert ('e8', 'g8') in legal
    rec = b.move('e8', 'g8')
    assert rec['special'] == 'castling'
    assert b.get_piece('g8') is not None and b.get_piece('g8').piece_type == 'king'
    assert b.get_piece('f8') is not None and b.get_piece('f8').piece_type == 'rook'

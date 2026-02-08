from quantum_chess.board import Board


def test_pawn_promotion():
    b = Board()
    # create a white pawn ready to promote on seventh rank
    b.set_piece('a7', None)
    b.set_piece('a2', None)
    b.set_piece('a7', None)
    pawn = b.get_piece('a2')
    # place white pawn at a7 and move to a8
    b.set_piece('a7', None)
    b.set_piece('a7', None)
    b.set_piece('a7', None)
    # place custom pawn
    from quantum_chess.pieces import Piece
    b.set_piece('a7', Piece(id='pA7', piece_type='pawn', color='white'))
    rec = b.move('a7', 'a8')
    assert rec['special'] == 'promotion'
    assert b.get_piece('a8').piece_type == 'queen'

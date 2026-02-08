from quantum_chess.board import Board


def test_simple_check_detection():
    b = Board()
    # place a black rook to give check to white king on e1
    from quantum_chess.pieces import Piece
    # clear pieces between a1 and e1
    b.set_piece('a1', None)
    b.set_piece('b1', None)
    b.set_piece('c1', None)
    b.set_piece('d1', None)
    # put black rook on a1
    b.set_piece('a1', Piece(id='rA1', piece_type='rook', color='black'))
    assert b.is_in_check('white')


def test_fools_mate_checkmate():
    b = Board()
    # sequence: f2f3, e7e5, g2g4, d8h4#
    b.move('f2', 'f3')
    b.move('e7', 'e5')
    b.move('g2', 'g4')
    b.move('d8', 'h4')
    assert b.is_in_check('white')
    assert b.is_checkmate('white')

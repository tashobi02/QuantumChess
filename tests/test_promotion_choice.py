from quantum_chess.board import Board
from quantum_chess.pieces import Piece


def test_promotion_choice_and_default():
    b = Board()
    # clear a-file and place white pawn on a7
    b.set_piece('a2', None)
    b.set_piece('a7', Piece(id='pA7', piece_type='pawn', color='white'))
    b.turn = 'white'
    # default promotion (no arg) should become queen
    rec = b.move('a7', 'a8')
    assert rec['special'] == 'promotion'
    assert b.get_piece('a8').piece_type == 'queen'

    # test explicit promotion to rook
    b = Board()
    b.set_piece('a2', None)
    b.set_piece('a7', Piece(id='pA7', piece_type='pawn', color='white'))
    rec2 = b.move('a7', 'a8', promotion='rook')
    assert rec2['special'] == 'promotion'
    assert b.get_piece('a8').piece_type == 'rook'

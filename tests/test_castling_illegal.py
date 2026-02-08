from quantum_chess.board import Board
from quantum_chess.pieces import Piece


def test_castling_blocked_through_check():
    b = Board()
    # prepare white kingside castling: clear f1 and g1
    b.set_piece('f1', None)
    b.set_piece('g1', None)
    # clear pawn on f2 and place a black rook on f2 attacking f1
    b.set_piece('f2', None)
    b.set_piece('f2', Piece(id='rF2', piece_type='rook', color='black'))

    # verify f1 is attacked by black
    assert b.is_square_attacked('f1', 'black')

    # castling should not be legal for white
    legal = b.generate_all_legal_moves('white')
    assert ('e1', 'g1') not in legal

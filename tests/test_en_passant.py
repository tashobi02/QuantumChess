from quantum_chess.board import Board
from quantum_chess.pieces import Piece


def test_en_passant_capture():
    b = Board()
    # clear path and set pieces
    b.set_piece('e5', Piece(id='pE5', piece_type='pawn', color='white'))
    b.set_piece('e2', None)
    b.set_piece('d7', Piece(id='pD7', piece_type='pawn', color='black'))
    b.set_piece('d2', None)

    # black to move: move d7 to d5 (double-step)
    b.turn = 'black'
    rec1 = b.move('d7', 'd5')
    assert b.en_passant == 'd6'

    # white can capture en-passant from e5 to d6
    b.turn = 'white'
    legal = b.generate_all_legal_moves('white')
    assert ('e5', 'd6') in legal
    rec2 = b.move('e5', 'd6')
    assert rec2['special'] == 'en_passant'
    # captured pawn (d5) should be gone
    assert b.get_piece('d5') is None
    # white pawn now on d6
    p = b.get_piece('d6')
    assert p and p.piece_type == 'pawn' and p.color == 'white'

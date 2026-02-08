from quantum_chess.board import Board


def test_pawn_and_knight_moves():
    b = Board()
    # at start, white pawn at e2 can move to e3 and e4
    moves = [m for m in b.generate_pseudo_legal_moves('e2')]
    targets = {to for frm, to in moves}
    assert 'e3' in targets and 'e4' in targets

    # knight b1 has two initial moves
    kmoves = [m for m in b.generate_pseudo_legal_moves('b1')]
    ktargets = {to for frm, to in kmoves}
    assert 'a3' in ktargets and 'c3' in ktargets

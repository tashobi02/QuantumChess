from typing import Tuple
from ..board import Board, coords_to_square, square_to_coords


def render_board_text(board: Board) -> None:
    """Print a simple ASCII board with pieces."""
    files = 'abcdefgh'
    ranks = '87654321'
    print('  ' + ' '.join(files))
    for r in ranks:
        row = [r]
        for f in files:
            sq = f + r
            p = board.get_piece(sq)
            ch = '.' if p is None else p.symbol()
            row.append(ch)
        print(' '.join(row))


def parse_move(text: str) -> Tuple[str, str]:
    """Parse simple move format like 'e2e4' or 'e7e8Q'. Returns (from,to)."""
    text = text.strip()
    if len(text) < 4:
        raise ValueError('move too short')
    from_sq = text[0:2]
    to_sq = text[2:4]
    return from_sq, to_sq


def run_cli():
    b = Board()
    while True:
        render_board_text(b)
        print(f"Turn: {b.turn}")
        try:
            s = input('move (e.g. e2e4) or q to quit: ').strip()
        except (EOFError, KeyboardInterrupt):
            print('\nExiting')
            break
        if s in ('q', 'quit', 'exit'):
            break
        try:
            frm, to = parse_move(s)
        except ValueError as e:
            print('Invalid input:', e)
            continue
        # check legality quickly
        legal = b.generate_all_legal_moves(b.turn)
        if (frm, to) not in legal:
            print('Illegal move')
            continue
        rec = b.move(frm, to)
        print('Moved:', rec)

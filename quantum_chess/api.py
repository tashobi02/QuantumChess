from typing import Dict, Any, Optional

from .board import Board

# Single shared board instance for simple plumbing/integration.
_BOARD = Board()


def get_board_state() -> Dict[str, Any]:
    """Return a serializable snapshot of the current board state.

    Structure:
    {
        'board': { 'a1': None | { 'piece_type': str, 'color': str, 'has_moved': bool } , ...},
        'turn': 'white'|'black',
        'en_passant': Optional[str],
        'halfmove_clock': int,
        'fullmove_number': int,
    }
    """
    out: Dict[str, Any] = {
        'board': {},
        'turn': _BOARD.turn,
        'en_passant': _BOARD.en_passant,
        'halfmove_clock': _BOARD.halfmove_clock,
        'fullmove_number': _BOARD.fullmove_number,
    }

    for sq, piece in _BOARD.board.items():
        if piece is None:
            out['board'][sq] = None
        else:
            out['board'][sq] = {
                'piece_type': piece.piece_type,
                'color': piece.color,
                'has_moved': bool(piece.has_moved),
                'id': getattr(piece, 'id', None),
            }

    return out


def apply_move(from_square: str, to_square: str) -> Dict[str, Any]:
    """Apply a move on the shared board.

    Returns a dict with `success` and additional info on failure or the undo record summary on success.
    This function wraps the engine's `make_move` and does not modify engine logic.
    """
    try:
        undo = _BOARD.make_move(from_square, to_square)
    except AssertionError as exc:
        return {'success': False, 'error': str(exc)}

    # Build a small summary from undo record (avoid returning raw objects)
    captured = undo.get('captured_piece')
    captured_id: Optional[str] = None
    if captured is not None:
        captured_id = getattr(captured, 'id', None)

    res = {
        'success': True,
        'from': from_square,
        'to': to_square,
        'moved_piece': getattr(undo.get('moved_piece'), 'id', None),
        'captured_piece': captured_id,
        'special': undo.get('special'),
        'en_passant': _BOARD.en_passant,
        'turn': _BOARD.turn,
    }
    return res


def reset_board() -> Dict[str, Any]:
    """Reset the shared board to the starting position and return the new state."""
    # Replace the shared Board instance with a fresh one to ensure a true reset
    global _BOARD
    _BOARD = Board()
    return get_board_state()


__all__ = ['get_board_state', 'apply_move']

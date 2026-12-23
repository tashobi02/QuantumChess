"""Rule-focused tests for the new backend.quantum engine."""

import sys
from pathlib import Path
from typing import Iterable, List

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from backend.quantum.board import QuantumBoard
from backend.quantum.engine import QuantumChessEngine
from backend.quantum.models import EntanglementRule
from backend.state import Color, PieceType, Position


class ScriptedSampler:
    """Deterministic Bernoulli outcomes for reproducible capture tests."""

    def __init__(self, outcomes: Iterable[bool]):
        self._outcomes: List[bool] = list(outcomes)

    def bernoulli(self, probability: float) -> bool:
        assert self._outcomes, f"No scripted outcomes left for p={probability:.3f}"
        return self._outcomes.pop(0)


def _empty_board(turn: Color = Color.WHITE) -> QuantumBoard:
    board = QuantumBoard()
    board.pieces = {}
    board.turn = turn
    board.move_number = 1
    board.move_log = []
    board.entanglement_rules = []
    board.en_passant.clear()
    board.winner = None
    return board


def _add_piece(
    board: QuantumBoard,
    piece_type: PieceType,
    color: Color,
    square: str,
    *,
    piece_id: str,
    branches: dict[Position, float] | None = None,
    has_moved: bool = False,
):
    if branches is None:
        branches = {Position.from_algebraic(square): 1.0}
    return board.add_piece(
        piece_type,
        color,
        Position.from_algebraic(square),
        piece_id=piece_id,
        has_moved=has_moved,
        branches=branches,
    )


def test_initial_state_is_classical_and_conserved() -> None:
    board = QuantumBoard()
    engine = QuantumChessEngine(board)

    assert len(board.pieces) == 32
    for piece in board.pieces.values():
        assert piece.existence_probability() == 1.0
        assert len(piece.branches) == 1
    engine.validate_state()


def test_split_then_merge_preserves_probability() -> None:
    board = _empty_board()
    knight = _add_piece(board, PieceType.KNIGHT, Color.WHITE, "b1", piece_id="wk1")
    engine = QuantumChessEngine(board)

    split = engine.split_move(knight.piece_id, Position.from_algebraic("b1"), Position.from_algebraic("a3"), Position.from_algebraic("c3"))
    assert split.success
    assert knight.probability_at(Position.from_algebraic("a3")) == 0.5
    assert knight.probability_at(Position.from_algebraic("c3")) == 0.5

    board.turn = Color.WHITE
    merge = engine.merge_move(knight.piece_id, Position.from_algebraic("a3"), Position.from_algebraic("c3"), Position.from_algebraic("b1"))
    assert merge.success
    assert knight.probability_at(Position.from_algebraic("b1")) == 1.0
    assert len(knight.branches) == 1


def test_merge_can_target_existing_source_square() -> None:
    board = _empty_board()
    knight = _add_piece(
        board,
        PieceType.KNIGHT,
        Color.WHITE,
        "b1",
        piece_id="wnm",
        branches={
            Position.from_algebraic("b1"): 0.4,
            Position.from_algebraic("c3"): 0.6,
        },
    )
    engine = QuantumChessEngine(board)

    legal_targets = engine.legal_merge_targets(
        knight.piece_id,
        Position.from_algebraic("b1"),
        Position.from_algebraic("c3"),
    )
    assert Position.from_algebraic("b1") in legal_targets

    outcome = engine.merge_move(
        knight.piece_id,
        Position.from_algebraic("b1"),
        Position.from_algebraic("c3"),
        Position.from_algebraic("b1"),
    )
    assert outcome.success
    assert knight.probability_at(Position.from_algebraic("b1")) == 1.0
    assert knight.probability_at(Position.from_algebraic("c3")) == 0.0


def test_merge_to_source_rejects_when_other_piece_occupies_target() -> None:
    board = _empty_board()
    knight = _add_piece(
        board,
        PieceType.KNIGHT,
        Color.WHITE,
        "b1",
        piece_id="wnm",
        branches={
            Position.from_algebraic("b1"): 0.5,
            Position.from_algebraic("c3"): 0.5,
        },
    )
    _add_piece(board, PieceType.PAWN, Color.BLACK, "b1", piece_id="bp_blocker")
    engine = QuantumChessEngine(board)

    outcome = engine.merge_move(
        knight.piece_id,
        Position.from_algebraic("b1"),
        Position.from_algebraic("c3"),
        Position.from_algebraic("b1"),
    )
    assert not outcome.success
    assert "occupied by another piece" in outcome.message


def test_split_is_blocked_when_branch_is_below_25_percent() -> None:
    board = _empty_board()
    piece = _add_piece(
        board,
        PieceType.BISHOP,
        Color.WHITE,
        "c1",
        piece_id="wb1",
        branches={
            Position.from_algebraic("c1"): 0.125,
            Position.from_algebraic("e3"): 0.875,
        },
    )
    engine = QuantumChessEngine(board)

    outcome = engine.split_move(
        piece.piece_id,
        Position.from_algebraic("c1"),
        Position.from_algebraic("b2"),
        Position.from_algebraic("d2"),
    )
    assert not outcome.success
    assert ">= 25%" in outcome.message


def test_single_blocker_pass_through_creates_entanglement() -> None:
    board = _empty_board()
    rook = _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr1")
    blocker = _add_piece(
        board,
        PieceType.KNIGHT,
        Color.BLACK,
        "a2",
        piece_id="bn1",
        branches={
            Position.from_algebraic("a2"): 0.5,
            Position.from_algebraic("h8"): 0.5,
        },
    )
    engine = QuantumChessEngine(board)

    outcome = engine.classical_move(rook.piece_id, Position.from_algebraic("a1"), Position.from_algebraic("a4"))
    assert outcome.success
    assert rook.probability_at(Position.from_algebraic("a4")) == 0.5
    assert rook.probability_at(Position.from_algebraic("a1")) == 0.5
    assert len(board.entanglement_rules) == 2

    events: List[str] = []
    engine._apply_observation(blocker, Position.from_algebraic("a2"), True, events)  # Test direct rule effect.
    assert rook.probability_at(Position.from_algebraic("a4")) == 0.0
    assert rook.probability_at(Position.from_algebraic("a1")) == 1.0


def test_split_can_pass_through_superposed_blocker() -> None:
    board = _empty_board()
    rook = _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr1")
    _add_piece(
        board,
        PieceType.KNIGHT,
        Color.BLACK,
        "a2",
        piece_id="bn1",
        branches={
            Position.from_algebraic("a2"): 0.5,
            Position.from_algebraic("h8"): 0.5,
        },
    )
    engine = QuantumChessEngine(board)

    first_targets = engine.legal_split_targets(rook.piece_id, Position.from_algebraic("a1"))
    assert Position.from_algebraic("a4") in first_targets

    second_targets = engine.legal_split_second_targets(
        rook.piece_id,
        Position.from_algebraic("a1"),
        Position.from_algebraic("a4"),
    )
    assert Position.from_algebraic("b1") in second_targets

    outcome = engine.split_move(
        rook.piece_id,
        Position.from_algebraic("a1"),
        Position.from_algebraic("a4"),
        Position.from_algebraic("b1"),
    )
    assert outcome.success
    assert rook.probability_at(Position.from_algebraic("a4")) == 0.25
    assert rook.probability_at(Position.from_algebraic("b1")) == 0.5
    assert rook.probability_at(Position.from_algebraic("a1")) == 0.25
    assert len(board.entanglement_rules) == 2


def test_split_pass_through_combines_source_blocked_mass_from_both_paths() -> None:
    board = _empty_board()
    rook = _add_piece(
        board,
        PieceType.ROOK,
        Color.WHITE,
        "a1",
        piece_id="wr1",
        branches={
            Position.from_algebraic("a1"): 0.5,
            Position.from_algebraic("h1"): 0.5,
        },
    )
    _add_piece(
        board,
        PieceType.BISHOP,
        Color.BLACK,
        "a2",
        piece_id="bb1",
        branches={
            Position.from_algebraic("a2"): 0.3,
            Position.from_algebraic("h8"): 0.7,
        },
    )
    _add_piece(
        board,
        PieceType.KNIGHT,
        Color.BLACK,
        "b1",
        piece_id="bn1",
        branches={
            Position.from_algebraic("b1"): 0.3,
            Position.from_algebraic("g8"): 0.7,
        },
    )
    engine = QuantumChessEngine(board)

    second_targets = engine.legal_split_second_targets(
        rook.piece_id,
        Position.from_algebraic("a1"),
        Position.from_algebraic("a4"),
    )
    assert Position.from_algebraic("d1") in second_targets

    outcome = engine.split_move(
        rook.piece_id,
        Position.from_algebraic("a1"),
        Position.from_algebraic("a4"),
        Position.from_algebraic("d1"),
    )
    assert outcome.success
    assert abs(rook.probability_at(Position.from_algebraic("a4")) - 0.175) < 1e-9
    assert abs(rook.probability_at(Position.from_algebraic("d1")) - 0.175) < 1e-9
    assert abs(rook.probability_at(Position.from_algebraic("a1")) - 0.15) < 1e-9
    assert abs(rook.probability_at(Position.from_algebraic("h1")) - 0.5) < 1e-9
    assert len(board.entanglement_rules) == 4


def test_multi_blocker_pass_through_keeps_blocked_mass_at_source() -> None:
    board = _empty_board(turn=Color.BLACK)
    queen = _add_piece(board, PieceType.QUEEN, Color.BLACK, "a1", piece_id="bq")
    _add_piece(
        board,
        PieceType.BISHOP,
        Color.WHITE,
        "c1",
        piece_id="wa",
        branches={
            Position.from_algebraic("c1"): 0.5,
            Position.from_algebraic("h8"): 0.5,
        },
    )
    _add_piece(
        board,
        PieceType.KNIGHT,
        Color.WHITE,
        "f1",
        piece_id="wb",
        branches={
            Position.from_algebraic("f1"): 0.25,
            Position.from_algebraic("g8"): 0.75,
        },
    )
    _add_piece(board, PieceType.KING, Color.WHITE, "e8", piece_id="wk")
    _add_piece(board, PieceType.KING, Color.BLACK, "a8", piece_id="bk")
    engine = QuantumChessEngine(board)

    outcome = engine.classical_move(
        queen.piece_id,
        Position.from_algebraic("a1"),
        Position.from_algebraic("g1"),
    )
    assert outcome.success
    assert abs(queen.probability_at(Position.from_algebraic("g1")) - 0.375) < 1e-9
    assert abs(queen.probability_at(Position.from_algebraic("a1")) - 0.625) < 1e-9
    assert queen.probability_at(Position.from_algebraic("c1")) == 0.0
    assert queen.probability_at(Position.from_algebraic("f1")) == 0.0
    assert len(board.entanglement_rules) == 2


def test_split_multi_blocker_paths_do_not_create_intermediate_branches() -> None:
    board = _empty_board(turn=Color.BLACK)
    queen = _add_piece(board, PieceType.QUEEN, Color.BLACK, "a1", piece_id="bq")
    _add_piece(
        board,
        PieceType.BISHOP,
        Color.WHITE,
        "c1",
        piece_id="wa",
        branches={
            Position.from_algebraic("c1"): 0.5,
            Position.from_algebraic("h8"): 0.5,
        },
    )
    _add_piece(
        board,
        PieceType.KNIGHT,
        Color.WHITE,
        "f1",
        piece_id="wb",
        branches={
            Position.from_algebraic("f1"): 0.25,
            Position.from_algebraic("g8"): 0.75,
        },
    )
    _add_piece(board, PieceType.KING, Color.WHITE, "e8", piece_id="wk")
    _add_piece(board, PieceType.KING, Color.BLACK, "a8", piece_id="bk")
    engine = QuantumChessEngine(board)

    outcome = engine.split_move(
        queen.piece_id,
        Position.from_algebraic("a1"),
        Position.from_algebraic("g1"),
        Position.from_algebraic("h1"),
    )
    assert outcome.success
    assert abs(queen.probability_at(Position.from_algebraic("g1")) - 0.1875) < 1e-9
    assert abs(queen.probability_at(Position.from_algebraic("h1")) - 0.1875) < 1e-9
    assert abs(queen.probability_at(Position.from_algebraic("a1")) - 0.625) < 1e-9
    assert queen.probability_at(Position.from_algebraic("c1")) == 0.0
    assert queen.probability_at(Position.from_algebraic("f1")) == 0.0
    assert len(board.entanglement_rules) == 4


def test_entanglement_observation_cascades_through_chain() -> None:
    board = _empty_board()
    trigger = _add_piece(board, PieceType.BISHOP, Color.BLACK, "a1", piece_id="bb0")
    piece_b = _add_piece(
        board,
        PieceType.ROOK,
        Color.WHITE,
        "b1",
        piece_id="wr1",
        branches={
            Position.from_algebraic("b1"): 0.5,
            Position.from_algebraic("b2"): 0.5,
        },
    )
    piece_c = _add_piece(
        board,
        PieceType.KNIGHT,
        Color.BLACK,
        "c1",
        piece_id="bn1",
        branches={
            Position.from_algebraic("c1"): 0.5,
            Position.from_algebraic("c2"): 0.5,
        },
    )
    board.entanglement_rules.extend(
        [
            EntanglementRule(
                trigger_piece_id="bb0",
                trigger_square=Position.from_algebraic("a1"),
                trigger_present=True,
                affected_piece_id="wr1",
                affected_square=Position.from_algebraic("b1"),
                reason="chain test step 1",
            ),
            EntanglementRule(
                trigger_piece_id="wr1",
                trigger_square=Position.from_algebraic("b1"),
                trigger_present=False,
                affected_piece_id="bn1",
                affected_square=Position.from_algebraic("c1"),
                reason="chain test step 2",
            ),
        ]
    )
    engine = QuantumChessEngine(board)

    events: List[str] = []
    engine._apply_observation(trigger, Position.from_algebraic("a1"), True, events)

    assert piece_b.probability_at(Position.from_algebraic("b1")) == 0.0
    assert piece_b.probability_at(Position.from_algebraic("b2")) == 1.0
    assert piece_c.probability_at(Position.from_algebraic("c1")) == 0.0
    assert piece_c.probability_at(Position.from_algebraic("c2")) == 1.0


def test_capture_fails_when_path_blocker_is_observed() -> None:
    board = _empty_board()
    _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr1")
    _add_piece(board, PieceType.BISHOP, Color.BLACK, "a2", piece_id="bb1")
    defender = _add_piece(board, PieceType.PAWN, Color.BLACK, "a4", piece_id="bp1")
    engine = QuantumChessEngine(board, sampler=ScriptedSampler([True, True]))

    outcome = engine.capture("wr1", Position.from_algebraic("a1"), Position.from_algebraic("a4"))
    assert outcome.success
    assert outcome.capture_succeeded is False
    rook = board.get_piece("wr1")
    assert rook is not None and rook.probability_at(Position.from_algebraic("a1")) == 1.0
    assert defender.probability_at(Position.from_algebraic("a4")) == 1.0


def test_regular_targets_exclude_capture_when_path_has_confirmed_blocker() -> None:
    board = _empty_board()
    rook = _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr1")
    _add_piece(board, PieceType.BISHOP, Color.BLACK, "a2", piece_id="bb1")
    _add_piece(board, PieceType.PAWN, Color.BLACK, "a4", piece_id="bp1")
    engine = QuantumChessEngine(board)

    legal = engine.legal_regular_targets(rook.piece_id, Position.from_algebraic("a1"))
    assert Position.from_algebraic("a4") not in legal["captures"]


def test_regular_targets_allow_capture_when_blocker_is_probabilistic() -> None:
    board = _empty_board()
    rook = _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr1")
    _add_piece(
        board,
        PieceType.BISHOP,
        Color.BLACK,
        "a2",
        piece_id="bb1",
        branches={
            Position.from_algebraic("a2"): 0.5,
            Position.from_algebraic("h8"): 0.5,
        },
    )
    _add_piece(board, PieceType.PAWN, Color.BLACK, "a4", piece_id="bp1")
    engine = QuantumChessEngine(board)

    legal = engine.legal_regular_targets(rook.piece_id, Position.from_algebraic("a1"))
    assert Position.from_algebraic("a4") in legal["captures"]


def test_non_sliding_capture_successfully_removes_defender() -> None:
    board = _empty_board()
    _add_piece(board, PieceType.KNIGHT, Color.WHITE, "b1", piece_id="wn1")
    defender = _add_piece(board, PieceType.PAWN, Color.BLACK, "c3", piece_id="bp1")
    engine = QuantumChessEngine(board, sampler=ScriptedSampler([True, True]))

    outcome = engine.capture("wn1", Position.from_algebraic("b1"), Position.from_algebraic("c3"))
    assert outcome.success
    assert outcome.capture_succeeded is True
    knight = board.get_piece("wn1")
    assert knight is not None and knight.probability_at(Position.from_algebraic("c3")) == 1.0
    assert defender.is_eliminated()


def test_pawn_diagonal_capture_to_empty_square_keeps_attacker_at_source() -> None:
    board = _empty_board()
    pawn = _add_piece(board, PieceType.PAWN, Color.WHITE, "e5", piece_id="wp1")
    defender = _add_piece(
        board,
        PieceType.KNIGHT,
        Color.BLACK,
        "d6",
        piece_id="bn1",
        branches={
            Position.from_algebraic("d6"): 0.5,
            Position.from_algebraic("f7"): 0.5,
        },
    )
    engine = QuantumChessEngine(board, sampler=ScriptedSampler([True, False]))

    outcome = engine.capture("wp1", Position.from_algebraic("e5"), Position.from_algebraic("d6"))
    assert outcome.success
    assert outcome.capture_succeeded is False
    assert pawn.probability_at(Position.from_algebraic("e5")) == 1.0
    assert pawn.probability_at(Position.from_algebraic("d6")) == 0.0
    assert defender.probability_at(Position.from_algebraic("f7")) == 1.0


def test_king_split_limits_and_merge_is_geometry_bound() -> None:
    board = _empty_board()
    king = _add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    engine = QuantumChessEngine(board)

    split = engine.split_move("wk", Position.from_algebraic("e1"), Position.from_algebraic("d1"), Position.from_algebraic("f1"))
    assert split.success
    assert king.probability_at(Position.from_algebraic("d1")) == 0.5
    assert king.probability_at(Position.from_algebraic("f1")) == 0.5

    board.turn = Color.WHITE
    second_split = engine.split_move("wk", Position.from_algebraic("d1"), Position.from_algebraic("c1"), Position.from_algebraic("c2"))
    assert second_split.success
    assert king.probability_at(Position.from_algebraic("c1")) == 0.25
    assert king.probability_at(Position.from_algebraic("c2")) == 0.25

    board.turn = Color.WHITE
    third_split = engine.split_move("wk", Position.from_algebraic("c1"), Position.from_algebraic("b1"), Position.from_algebraic("b2"))
    assert not third_split.success
    assert "50%" in third_split.message

    board.turn = Color.WHITE
    merge = engine.merge_move("wk", Position.from_algebraic("c2"), Position.from_algebraic("f1"), Position.from_algebraic("e1"))
    assert not merge.success
    assert "legally reach merge destination" in merge.message


def test_king_merge_allowed_when_reachable() -> None:
    board = _empty_board()
    king = _add_piece(
        board,
        PieceType.KING,
        Color.WHITE,
        "d1",
        piece_id="wk",
        branches={
            Position.from_algebraic("d1"): 0.5,
            Position.from_algebraic("e2"): 0.5,
        },
    )
    engine = QuantumChessEngine(board)

    legal_targets = engine.legal_merge_targets(
        king.piece_id,
        Position.from_algebraic("d1"),
        Position.from_algebraic("e2"),
    )
    assert Position.from_algebraic("e1") in legal_targets
    assert Position.from_algebraic("d1") in legal_targets

    merge = engine.merge_move(
        king.piece_id,
        Position.from_algebraic("d1"),
        Position.from_algebraic("e2"),
        Position.from_algebraic("d1"),
    )
    assert merge.success
    assert king.probability_at(Position.from_algebraic("d1")) == 1.0


def test_split_castling_splits_rook_and_king() -> None:
    board = _empty_board()
    king = _add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    rook = _add_piece(board, PieceType.ROOK, Color.WHITE, "h1", piece_id="wr")
    engine = QuantumChessEngine(board)

    outcome = engine.split_move("wk", Position.from_algebraic("e1"), Position.from_algebraic("g1"), Position.from_algebraic("d1"))
    assert outcome.success
    assert king.probability_at(Position.from_algebraic("g1")) == 0.5
    assert king.probability_at(Position.from_algebraic("d1")) == 0.5
    assert rook.probability_at(Position.from_algebraic("f1")) == 0.5
    assert rook.probability_at(Position.from_algebraic("h1")) == 0.5


def test_split_castling_both_sides_allowed_with_two_rooks() -> None:
    board = _empty_board()
    king = _add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    rook_q = _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr_q")
    rook_k = _add_piece(board, PieceType.ROOK, Color.WHITE, "h1", piece_id="wr_k")
    _add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
    engine = QuantumChessEngine(board)

    second_targets = engine.legal_split_second_targets(
        king.piece_id,
        Position.from_algebraic("e1"),
        Position.from_algebraic("c1"),
    )
    assert Position.from_algebraic("g1") in second_targets

    outcome = engine.split_move(
        king.piece_id,
        Position.from_algebraic("e1"),
        Position.from_algebraic("c1"),
        Position.from_algebraic("g1"),
    )
    assert outcome.success
    assert king.probability_at(Position.from_algebraic("c1")) == 0.5
    assert king.probability_at(Position.from_algebraic("g1")) == 0.5
    assert rook_q.probability_at(Position.from_algebraic("a1")) == 0.5
    assert rook_q.probability_at(Position.from_algebraic("d1")) == 0.5
    assert rook_k.probability_at(Position.from_algebraic("h1")) == 0.5
    assert rook_k.probability_at(Position.from_algebraic("f1")) == 0.5


def test_classical_castling_targets_include_both_sides() -> None:
    board = _empty_board()
    king = _add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr_a")
    _add_piece(board, PieceType.ROOK, Color.WHITE, "h1", piece_id="wr_h")
    _add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
    engine = QuantumChessEngine(board)

    legal = engine.legal_regular_targets(king.piece_id, Position.from_algebraic("e1"))
    assert Position.from_algebraic("c1") in legal["moves"]
    assert Position.from_algebraic("g1") in legal["moves"]


def test_queenside_castling_is_not_listed_when_intermediate_square_is_occupied() -> None:
    board = _empty_board()
    king = _add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr_a")
    _add_piece(board, PieceType.KNIGHT, Color.WHITE, "d1", piece_id="wn_block")
    _add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
    engine = QuantumChessEngine(board)

    legal = engine.legal_regular_targets(king.piece_id, Position.from_algebraic("e1"))
    assert Position.from_algebraic("c1") not in legal["moves"]


def test_king_cannot_capture_using_castling_displacement() -> None:
    board = _empty_board()
    king = _add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr_a")
    _add_piece(board, PieceType.BISHOP, Color.BLACK, "c1", piece_id="bb_target")
    _add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
    engine = QuantumChessEngine(board)

    legal = engine.legal_regular_targets(king.piece_id, Position.from_algebraic("e1"))
    assert Position.from_algebraic("c1") not in legal["captures"]

    outcome = engine.capture("wk", Position.from_algebraic("e1"), Position.from_algebraic("c1"))
    assert not outcome.success
    assert "Illegal geometry" in outcome.message


def test_split_castling_queenside_disallows_inline_second_branch() -> None:
    board = _empty_board()
    _add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr")
    _add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
    engine = QuantumChessEngine(board)

    second_targets = engine.legal_split_second_targets(
        "wk",
        Position.from_algebraic("e1"),
        Position.from_algebraic("c1"),
    )
    assert Position.from_algebraic("d1") not in second_targets
    assert Position.from_algebraic("g1") not in second_targets
    assert Position.from_algebraic("f1") in second_targets

    outcome = engine.split_move(
        "wk",
        Position.from_algebraic("e1"),
        Position.from_algebraic("c1"),
        Position.from_algebraic("d1"),
    )
    assert not outcome.success
    assert "castling line" in outcome.message


def test_split_castling_queenside_still_allowed_with_valid_second_branch() -> None:
    board = _empty_board()
    king = _add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    rook = _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr")
    _add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
    engine = QuantumChessEngine(board)

    outcome = engine.split_move(
        "wk",
        Position.from_algebraic("e1"),
        Position.from_algebraic("c1"),
        Position.from_algebraic("f1"),
    )
    assert outcome.success
    assert king.probability_at(Position.from_algebraic("c1")) == 0.5
    assert king.probability_at(Position.from_algebraic("f1")) == 0.5
    assert rook.probability_at(Position.from_algebraic("a1")) == 0.5
    assert rook.probability_at(Position.from_algebraic("d1")) == 0.5


def test_en_passant_uses_capture_observation_pipeline() -> None:
    board = _empty_board()
    _add_piece(board, PieceType.PAWN, Color.WHITE, "e5", piece_id="wp")
    defender = _add_piece(board, PieceType.PAWN, Color.BLACK, "d5", piece_id="bp")
    board.en_passant.target_square = Position.from_algebraic("d6")
    board.en_passant.capture_square = Position.from_algebraic("d5")
    board.en_passant.pawn_piece_id = "bp"
    engine = QuantumChessEngine(board, sampler=ScriptedSampler([True, True]))

    outcome = engine.capture("wp", Position.from_algebraic("e5"), Position.from_algebraic("d6"))
    assert outcome.success
    assert outcome.capture_succeeded is True
    white_pawn = board.get_piece("wp")
    assert white_pawn is not None and white_pawn.probability_at(Position.from_algebraic("d6")) == 1.0
    assert defender.is_eliminated()


def test_promotion_replaces_pawn_with_queen_and_transfers_links() -> None:
    board = _empty_board()
    pawn = _add_piece(
        board,
        PieceType.PAWN,
        Color.WHITE,
        "a7",
        piece_id="wp",
        branches={
            Position.from_algebraic("a7"): 0.5,
            Position.from_algebraic("b7"): 0.5,
        },
    )
    _add_piece(board, PieceType.BISHOP, Color.BLACK, "h8", piece_id="bb")
    board.entanglement_rules.append(
        EntanglementRule(
            trigger_piece_id="bb",
            trigger_square=Position.from_algebraic("h8"),
            trigger_present=True,
            affected_piece_id="wp",
            affected_square=Position.from_algebraic("b7"),
            reason="manual link for promotion test",
        )
    )
    engine = QuantumChessEngine(board)

    outcome = engine.classical_move("wp", Position.from_algebraic("a7"), Position.from_algebraic("a8"))
    assert outcome.success
    assert outcome.promoted_piece_id is not None
    assert board.get_piece("wp") is None
    promoted = board.get_piece(outcome.promoted_piece_id)
    assert promoted is not None
    assert promoted.piece_type == PieceType.QUEEN
    assert promoted.probability_at(Position.from_algebraic("a8")) == 0.5
    assert promoted.probability_at(Position.from_algebraic("b7")) == 0.5
    assert any(rule.affected_piece_id == promoted.piece_id for rule in board.entanglement_rules)
    assert pawn.piece_id == "wp"


def test_entanglement_link_does_not_delete_settled_piece_on_later_capture() -> None:
    board = _empty_board()
    rook = _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr1")
    _add_piece(board, PieceType.BISHOP, Color.WHITE, "b1", piece_id="wb1")
    knight = _add_piece(
        board,
        PieceType.KNIGHT,
        Color.BLACK,
        "a2",
        piece_id="bn1",
        branches={
            Position.from_algebraic("a2"): 0.5,
            Position.from_algebraic("c3"): 0.5,
        },
    )
    _add_piece(
        board,
        PieceType.BISHOP,
        Color.BLACK,
        "a6",
        piece_id="bb1",
        branches={
            Position.from_algebraic("a6"): 0.5,
            Position.from_algebraic("h6"): 0.5,
        },
    )
    _add_piece(board, PieceType.PAWN, Color.BLACK, "a7", piece_id="bp1")
    _add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    _add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
    engine = QuantumChessEngine(board, sampler=ScriptedSampler([True, True, True, True]))

    move = engine.classical_move("wr1", Position.from_algebraic("a1"), Position.from_algebraic("a4"))
    assert move.success
    assert rook.probability_at(Position.from_algebraic("a4")) == 0.5
    assert rook.probability_at(Position.from_algebraic("a1")) == 0.5
    assert len(board.entanglement_rules) == 2

    # Observe the rook present at a4 via a blocked capture attempt so it stays settled at a4.
    board.turn = Color.WHITE
    blocked_capture = engine.capture("wr1", Position.from_algebraic("a4"), Position.from_algebraic("a7"))
    assert blocked_capture.success
    assert blocked_capture.capture_succeeded is False
    assert rook.probability_at(Position.from_algebraic("a4")) == 1.0
    assert not any(
        rule.trigger_piece_id == "wr1" or rule.affected_piece_id == "wr1"
        for rule in board.entanglement_rules
    )

    # Capturing the knight on a2 must not eliminate the already-settled rook on a4.
    board.turn = Color.WHITE
    knight_capture = engine.capture("wb1", Position.from_algebraic("b1"), Position.from_algebraic("a2"))
    assert knight_capture.success
    assert knight_capture.capture_succeeded is True
    assert knight.is_eliminated()
    assert not rook.is_eliminated()
    assert rook.probability_at(Position.from_algebraic("a4")) == 1.0
    engine.validate_state()


def test_entanglement_callback_refuses_last_branch_and_logs_real_removals() -> None:
    # Part A: callback refuses to remove a piece's last remaining branch even if a link exists.
    board = _empty_board()
    rook = _add_piece(board, PieceType.ROOK, Color.WHITE, "a4", piece_id="wr1")
    knight = _add_piece(
        board,
        PieceType.KNIGHT,
        Color.BLACK,
        "a2",
        piece_id="bn1",
        branches={
            Position.from_algebraic("a2"): 0.5,
            Position.from_algebraic("c3"): 0.5,
        },
    )
    board.entanglement_rules.append(
        EntanglementRule(
            trigger_piece_id="bn1",
            trigger_square=Position.from_algebraic("a2"),
            trigger_present=True,
            affected_piece_id="wr1",
            affected_square=Position.from_algebraic("a4"),
            reason="manual last-branch guard test",
        )
    )
    engine = QuantumChessEngine(board)

    events: List[str] = []
    engine._apply_observation(knight, Position.from_algebraic("a2"), True, events)
    assert not rook.is_eliminated()
    assert rook.probability_at(Position.from_algebraic("a4")) == 1.0

    # Part B: legitimate entanglement removal logs into the caller's events list.
    board2 = _empty_board()
    rook2 = _add_piece(board2, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr1")
    knight2 = _add_piece(
        board2,
        PieceType.KNIGHT,
        Color.BLACK,
        "a2",
        piece_id="bn1",
        branches={
            Position.from_algebraic("a2"): 0.5,
            Position.from_algebraic("c3"): 0.5,
        },
    )
    engine2 = QuantumChessEngine(board2)
    assert engine2.classical_move("wr1", Position.from_algebraic("a1"), Position.from_algebraic("a4")).success

    events2: List[str] = []
    engine2._apply_observation(knight2, Position.from_algebraic("a2"), True, events2)
    assert rook2.probability_at(Position.from_algebraic("a4")) == 0.0
    assert rook2.probability_at(Position.from_algebraic("a1")) == 1.0
    assert any("Removed wr1@a4" in entry for entry in events2)


def test_stale_link_dropped_when_piece_settles_cannot_fire_after_new_pass_through() -> None:
    board = _empty_board()
    rook = _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr1")
    knight = _add_piece(
        board,
        PieceType.KNIGHT,
        Color.BLACK,
        "a2",
        piece_id="bn1",
        branches={
            Position.from_algebraic("a2"): 0.5,
            Position.from_algebraic("c3"): 0.5,
        },
    )
    _add_piece(
        board,
        PieceType.BISHOP,
        Color.BLACK,
        "a5",
        piece_id="bb1",
        branches={
            Position.from_algebraic("a5"): 0.5,
            Position.from_algebraic("h5"): 0.5,
        },
    )
    engine = QuantumChessEngine(board)

    assert engine.classical_move("wr1", Position.from_algebraic("a1"), Position.from_algebraic("a4")).success
    events: List[str] = []
    engine._apply_observation(rook, Position.from_algebraic("a4"), True, events)
    assert rook.probability_at(Position.from_algebraic("a4")) == 1.0

    # Rook passes through a different blocker, gaining a second branch at a7.
    board.turn = Color.WHITE
    assert engine.classical_move("wr1", Position.from_algebraic("a4"), Position.from_algebraic("a7")).success
    assert rook.probability_at(Position.from_algebraic("a4")) == 0.5
    assert rook.probability_at(Position.from_algebraic("a7")) == 0.5

    # Observing the old knight must not remove the rook's a4 branch.
    events2: List[str] = []
    engine._apply_observation(knight, Position.from_algebraic("a2"), True, events2)
    assert rook.probability_at(Position.from_algebraic("a4")) == 0.5
    assert rook.probability_at(Position.from_algebraic("a7")) == 0.5


def test_observation_present_implies_absence_on_other_former_squares() -> None:
    board = _empty_board()
    rook = _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr1")
    _add_piece(board, PieceType.BISHOP, Color.WHITE, "b2", piece_id="wb1")
    knight = _add_piece(
        board,
        PieceType.KNIGHT,
        Color.BLACK,
        "a2",
        piece_id="bn1",
        branches={
            Position.from_algebraic("a2"): 0.5,
            Position.from_algebraic("c3"): 0.5,
        },
    )
    _add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    _add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
    engine = QuantumChessEngine(board, sampler=ScriptedSampler([True, True]))

    assert engine.classical_move("wr1", Position.from_algebraic("a1"), Position.from_algebraic("a4")).success
    assert rook.probability_at(Position.from_algebraic("a1")) == 0.5
    assert rook.probability_at(Position.from_algebraic("a4")) == 0.5

    # Observing the knight present on c3 implies it was absent on a2, settling the rook at a4.
    board.turn = Color.WHITE
    outcome = engine.capture("wb1", Position.from_algebraic("b2"), Position.from_algebraic("c3"))
    assert outcome.success
    assert outcome.capture_succeeded is True
    assert knight.is_eliminated()
    assert rook.probability_at(Position.from_algebraic("a4")) == 1.0
    assert rook.probability_at(Position.from_algebraic("a1")) == 0.0
    assert len(rook.branches) == 1
    engine.validate_state()


def test_observation_absent_with_one_branch_left_implies_presence_on_remaining_square() -> None:
    board = _empty_board()
    rook = _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr1")
    _add_piece(board, PieceType.BISHOP, Color.WHITE, "b2", piece_id="wb1")
    knight = _add_piece(
        board,
        PieceType.KNIGHT,
        Color.BLACK,
        "a2",
        piece_id="bn1",
        branches={
            Position.from_algebraic("a2"): 0.5,
            Position.from_algebraic("c3"): 0.5,
        },
    )
    _add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    _add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
    engine = QuantumChessEngine(board, sampler=ScriptedSampler([True, False]))

    assert engine.classical_move("wr1", Position.from_algebraic("a1"), Position.from_algebraic("a4")).success
    assert rook.probability_at(Position.from_algebraic("a1")) == 0.5
    assert rook.probability_at(Position.from_algebraic("a4")) == 0.5

    # Observing the knight absent from c3 leaves only a2, implying knight present at a2 and settling rook at a1.
    board.turn = Color.WHITE
    outcome = engine.capture("wb1", Position.from_algebraic("b2"), Position.from_algebraic("c3"))
    assert outcome.success
    assert outcome.capture_succeeded is False
    assert knight.probability_at(Position.from_algebraic("a2")) == 1.0
    assert rook.probability_at(Position.from_algebraic("a1")) == 1.0
    assert rook.probability_at(Position.from_algebraic("a4")) == 0.0
    assert len(rook.branches) == 1
    engine.validate_state()


def test_king_cannot_castle_after_capturing_on_d1() -> None:
    board = _empty_board()
    king = _add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr_a")
    _add_piece(board, PieceType.ROOK, Color.WHITE, "h1", piece_id="wr_h")
    _add_piece(board, PieceType.PAWN, Color.BLACK, "d1", piece_id="bp1")
    _add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
    engine = QuantumChessEngine(board, sampler=ScriptedSampler([True, True]))

    capture_outcome = engine.capture("wk", Position.from_algebraic("e1"), Position.from_algebraic("d1"))
    assert capture_outcome.success
    assert capture_outcome.capture_succeeded is True
    assert king.probability_at(Position.from_algebraic("d1")) == 1.0
    assert king.has_moved is True

    board.turn = Color.WHITE
    regular = engine.legal_regular_targets("wk", Position.from_algebraic("d1"))
    assert Position.from_algebraic("f1") not in regular["moves"]
    assert Position.from_algebraic("b1") not in regular["moves"]
    assert not engine.classical_move("wk", Position.from_algebraic("d1"), Position.from_algebraic("f1")).success

    split_targets = engine.legal_split_targets("wk", Position.from_algebraic("d1"))
    assert Position.from_algebraic("f1") not in split_targets
    assert not engine.split_move(
        "wk",
        Position.from_algebraic("d1"),
        Position.from_algebraic("f1"),
        Position.from_algebraic("e1"),
    ).success

    # Even if a king on a non-home square has has_moved=False, castling geometry must reject it.
    off_home_white = _empty_board(turn=Color.WHITE)
    _add_piece(off_home_white, PieceType.KING, Color.WHITE, "d1", piece_id="wk", has_moved=False)
    _add_piece(off_home_white, PieceType.ROOK, Color.WHITE, "h1", piece_id="wr_h", has_moved=False)
    _add_piece(off_home_white, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
    white_engine = QuantumChessEngine(off_home_white)
    assert Position.from_algebraic("f1") not in white_engine.legal_regular_targets("wk", Position.from_algebraic("d1"))["moves"]
    assert not white_engine.classical_move("wk", Position.from_algebraic("d1"), Position.from_algebraic("f1")).success
    assert Position.from_algebraic("f1") not in white_engine.legal_split_targets("wk", Position.from_algebraic("d1"))

    off_home_black = _empty_board(turn=Color.BLACK)
    _add_piece(off_home_black, PieceType.KING, Color.BLACK, "d8", piece_id="bk", has_moved=False)
    _add_piece(off_home_black, PieceType.ROOK, Color.BLACK, "h8", piece_id="br_h", has_moved=False)
    _add_piece(off_home_black, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    black_engine = QuantumChessEngine(off_home_black)
    assert Position.from_algebraic("f8") not in black_engine.legal_regular_targets("bk", Position.from_algebraic("d8"))["moves"]
    assert not black_engine.classical_move("bk", Position.from_algebraic("d8"), Position.from_algebraic("f8")).success
    assert Position.from_algebraic("f8") not in black_engine.legal_split_targets("bk", Position.from_algebraic("d8"))


def test_normal_and_split_castling_work_for_both_colors() -> None:
    # White normal kingside castling.
    board_wk = _empty_board(turn=Color.WHITE)
    wk = _add_piece(board_wk, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    wr_h = _add_piece(board_wk, PieceType.ROOK, Color.WHITE, "h1", piece_id="wr_h")
    _add_piece(board_wk, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
    eng_wk = QuantumChessEngine(board_wk)
    assert eng_wk.classical_move("wk", Position.from_algebraic("e1"), Position.from_algebraic("g1")).success
    assert wk.probability_at(Position.from_algebraic("g1")) == 1.0
    assert wr_h.probability_at(Position.from_algebraic("f1")) == 1.0

    # Black normal kingside and queenside castling.
    board_bk = _empty_board(turn=Color.BLACK)
    bk = _add_piece(board_bk, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
    br_h = _add_piece(board_bk, PieceType.ROOK, Color.BLACK, "h8", piece_id="br_h")
    _add_piece(board_bk, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    eng_bk = QuantumChessEngine(board_bk)
    assert Position.from_algebraic("g8") in eng_bk.legal_regular_targets("bk", Position.from_algebraic("e8"))["moves"]
    assert eng_bk.classical_move("bk", Position.from_algebraic("e8"), Position.from_algebraic("g8")).success
    assert bk.probability_at(Position.from_algebraic("g8")) == 1.0
    assert br_h.probability_at(Position.from_algebraic("f8")) == 1.0

    board_bq = _empty_board(turn=Color.BLACK)
    bk_q = _add_piece(board_bq, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
    br_a = _add_piece(board_bq, PieceType.ROOK, Color.BLACK, "a8", piece_id="br_a")
    _add_piece(board_bq, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    eng_bq = QuantumChessEngine(board_bq)
    assert Position.from_algebraic("c8") in eng_bq.legal_regular_targets("bk", Position.from_algebraic("e8"))["moves"]
    assert eng_bq.classical_move("bk", Position.from_algebraic("e8"), Position.from_algebraic("c8")).success
    assert bk_q.probability_at(Position.from_algebraic("c8")) == 1.0
    assert br_a.probability_at(Position.from_algebraic("d8")) == 1.0

    # Black split castling (one-sided) and White split castling.
    board_bs = _empty_board(turn=Color.BLACK)
    bk_s = _add_piece(board_bs, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
    br_s = _add_piece(board_bs, PieceType.ROOK, Color.BLACK, "h8", piece_id="br_h")
    _add_piece(board_bs, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    eng_bs = QuantumChessEngine(board_bs)
    assert Position.from_algebraic("g8") in eng_bs.legal_split_targets("bk", Position.from_algebraic("e8"))
    assert eng_bs.split_move("bk", Position.from_algebraic("e8"), Position.from_algebraic("g8"), Position.from_algebraic("d8")).success
    assert bk_s.probability_at(Position.from_algebraic("g8")) == 0.5
    assert bk_s.probability_at(Position.from_algebraic("d8")) == 0.5
    assert br_s.probability_at(Position.from_algebraic("h8")) == 0.5
    assert br_s.probability_at(Position.from_algebraic("f8")) == 0.5

    board_ws = _empty_board(turn=Color.WHITE)
    wk_s = _add_piece(board_ws, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    wr_s = _add_piece(board_ws, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr_a")
    _add_piece(board_ws, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
    eng_ws = QuantumChessEngine(board_ws)
    assert eng_ws.split_move("wk", Position.from_algebraic("e1"), Position.from_algebraic("c1"), Position.from_algebraic("f1")).success
    assert wk_s.probability_at(Position.from_algebraic("c1")) == 0.5
    assert wk_s.probability_at(Position.from_algebraic("f1")) == 0.5
    assert wr_s.probability_at(Position.from_algebraic("a1")) == 0.5
    assert wr_s.probability_at(Position.from_algebraic("d1")) == 0.5


def test_failed_single_blocker_pass_through_on_simulation_clone_leaves_board_unchanged() -> None:
    board = _empty_board()
    _add_piece(
        board,
        PieceType.ROOK,
        Color.WHITE,
        "a1",
        piece_id="wr1",
        branches={
            Position.from_algebraic("a1"): 0.5,
            Position.from_algebraic("g1"): 0.5,
        },
    )
    _add_piece(
        board,
        PieceType.KNIGHT,
        Color.BLACK,
        "a2",
        piece_id="bn1",
        branches={
            Position.from_algebraic("a2"): 0.8,
            Position.from_algebraic("c3"): 0.2,
        },
    )
    _add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    _add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
    engine = QuantumChessEngine(board)
    clone = engine.clone_for_simulation(ScriptedSampler([]))
    before = clone.board.copy()

    outcome = clone.classical_move("wr1", Position.from_algebraic("a1"), Position.from_algebraic("a4"))
    assert outcome.success is False
    assert clone.board == before
    clone.validate_state()


def test_failed_multi_blocker_pass_through_on_simulation_clone_leaves_board_unchanged() -> None:
    board = _empty_board()
    _add_piece(
        board,
        PieceType.ROOK,
        Color.WHITE,
        "a1",
        piece_id="wr1",
        branches={
            Position.from_algebraic("a1"): 0.5,
            Position.from_algebraic("g1"): 0.5,
        },
    )
    _add_piece(
        board,
        PieceType.KNIGHT,
        Color.BLACK,
        "a2",
        piece_id="bn1",
        branches={
            Position.from_algebraic("a2"): 0.5,
            Position.from_algebraic("c3"): 0.5,
        },
    )
    _add_piece(
        board,
        PieceType.BISHOP,
        Color.BLACK,
        "a3",
        piece_id="bb1",
        branches={
            Position.from_algebraic("a3"): 0.6,
            Position.from_algebraic("h3"): 0.4,
        },
    )
    _add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    _add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
    engine = QuantumChessEngine(board)
    clone = engine.clone_for_simulation(ScriptedSampler([]))
    before = clone.board.copy()

    outcome = clone.classical_move("wr1", Position.from_algebraic("a1"), Position.from_algebraic("a5"))
    assert outcome.success is False
    assert clone.board == before
    clone.validate_state()


def test_pawn_split_leaves_no_en_passant_square() -> None:
    board = _empty_board(turn=Color.WHITE)
    _add_piece(board, PieceType.PAWN, Color.WHITE, "e2", piece_id="wp")
    black_pawn = _add_piece(board, PieceType.PAWN, Color.BLACK, "d4", piece_id="bp")
    _add_piece(board, PieceType.PAWN, Color.BLACK, "a7", piece_id="bp2")
    _add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    _add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
    engine = QuantumChessEngine(board)

    white_split = engine.split_move(
        "wp",
        Position.from_algebraic("e2"),
        Position.from_algebraic("e3"),
        Position.from_algebraic("e4"),
    )
    assert white_split.success
    assert board.en_passant.target_square is None
    assert board.en_passant.capture_square is None
    assert board.en_passant.pawn_piece_id is None
    # The branch on e3 is captured directly rather than via en passant.
    assert not engine._is_en_passant_capture(
        black_pawn,
        Position.from_algebraic("d4"),
        Position.from_algebraic("e3"),
    )
    assert Position.from_algebraic("e3") in engine.legal_regular_targets("bp", Position.from_algebraic("d4"))["captures"]

    black_split = engine.split_move(
        "bp2",
        Position.from_algebraic("a7"),
        Position.from_algebraic("a6"),
        Position.from_algebraic("a5"),
    )
    assert black_split.success
    assert board.en_passant.target_square is None
    assert board.en_passant.capture_square is None
    assert board.en_passant.pawn_piece_id is None


def test_failed_split_over_classical_blocker_without_history_leaves_board_unchanged() -> None:
    board = _empty_board(turn=Color.WHITE)
    rook = _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr1")
    _add_piece(board, PieceType.PAWN, Color.BLACK, "a2", piece_id="bp1")
    engine = QuantumChessEngine(board, _record_history=False)
    before = engine.board.copy()

    outcome = engine.split_move(
        rook.piece_id,
        Position.from_algebraic("a1"),
        Position.from_algebraic("a4"),
        Position.from_algebraic("h1"),
    )
    assert outcome.success is False
    assert engine.board == before
    assert rook.branches == {Position.from_algebraic("a1"): 1.0}
    assert rook.has_moved is False
    assert board.entanglement_rules == []
    engine.validate_state()

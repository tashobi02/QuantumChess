"""Rule-focused tests for the new backend.quantum engine."""

import sys
from pathlib import Path
from typing import Iterable, List

import pytest

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from backend.ai.actions import apply_action, enumerate_legal_actions
from backend.quantum.board import QuantumBoard
from backend.quantum.engine import QuantumChessEngine
from backend.quantum.geometry import squares_between
from backend.quantum.models import EntanglementRule
from backend.replay_state import deserialize_quantum_board, serialize_quantum_board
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
    assert len(board.entanglement_rules) == 2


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


# ---------------------------------------------------------------------------
# Brute-force joint-state helpers for small-board entanglement parity checks
# ---------------------------------------------------------------------------
def _joint_from_independent(
    distributions: dict[str, dict[str, float]],
) -> dict[tuple[tuple[str, str], ...], float]:
    piece_ids = sorted(distributions.keys())
    worlds: dict[tuple[tuple[str, str], ...], float] = {(): 1.0}
    for piece_id in piece_ids:
        next_worlds: dict[tuple[tuple[str, str], ...], float] = {}
        for state, weight in worlds.items():
            for sq, prob in distributions[piece_id].items():
                key = state + ((piece_id, sq),)
                next_worlds[key] = next_worlds.get(key, 0.0) + weight * prob
        worlds = next_worlds
    return worlds


def _joint_step_move(
    state: tuple[tuple[str, str], ...],
    piece_id: str,
    source: str,
    target: str,
) -> tuple[tuple[str, str], ...]:
    mapping = dict(state)
    if mapping.get(piece_id) != source:
        return state
    intermediate = {
        sq.to_algebraic()
        for sq in squares_between(Position.from_algebraic(source), Position.from_algebraic(target))
    }
    occupied_by_other = {sq for pid, sq in mapping.items() if pid != piece_id}
    if intermediate & occupied_by_other:
        return state
    mapping[piece_id] = target
    return tuple(sorted(mapping.items()))


def _joint_classical_move(
    worlds: dict[tuple[tuple[str, str], ...], float],
    piece_id: str,
    source: str,
    target: str,
) -> dict[tuple[tuple[str, str], ...], float]:
    result: dict[tuple[tuple[str, str], ...], float] = {}
    for state, weight in worlds.items():
        next_state = _joint_step_move(state, piece_id, source, target)
        result[next_state] = result.get(next_state, 0.0) + weight
    return result


def _joint_split_move(
    worlds: dict[tuple[tuple[str, str], ...], float],
    piece_id: str,
    source: str,
    target_a: str,
    target_b: str,
) -> dict[tuple[tuple[str, str], ...], float]:
    result: dict[tuple[tuple[str, str], ...], float] = {}
    for state, weight in worlds.items():
        if dict(state).get(piece_id) != source:
            result[state] = result.get(state, 0.0) + weight
            continue
        for target in (target_a, target_b):
            next_state = _joint_step_move(state, piece_id, source, target)
            result[next_state] = result.get(next_state, 0.0) + weight / 2.0
    return result


def _joint_condition(
    worlds: dict[tuple[tuple[str, str], ...], float],
    piece_id: str,
    square: str,
    present: bool,
) -> dict[tuple[tuple[str, str], ...], float]:
    filtered = {
        state: weight
        for state, weight in worlds.items()
        if (dict(state).get(piece_id) == square) == present and weight > 0.0
    }
    total = sum(filtered.values())
    assert total > 0.0, f"Condition {piece_id}@{square}={present} has zero probability"
    return {state: weight / total for state, weight in filtered.items()}


def _joint_marginal(
    worlds: dict[tuple[tuple[str, str], ...], float],
    piece_id: str,
) -> dict[str, float]:
    marginal: dict[str, float] = {}
    for state, weight in worlds.items():
        if weight <= 1e-12:
            continue
        sq = dict(state)[piece_id]
        marginal[sq] = marginal.get(sq, 0.0) + weight
    return marginal


def _piece_marginal(piece) -> dict[str, float]:
    return {sq.to_algebraic(): prob for sq, prob in piece.branches.items() if prob > 1e-12}


def _assert_marginals_close(actual: dict[str, float], expected: dict[str, float], tol: float = 1e-9) -> None:
    assert set(actual.keys()) == set(expected.keys()), f"Support mismatch: {actual} vs {expected}"
    for sq, exp_prob in expected.items():
        assert abs(actual[sq] - exp_prob) <= tol, f"Prob mismatch at {sq}: {actual[sq]} vs {exp_prob}"


def test_single_blocker_pass_through_matches_brute_force_exact() -> None:
    for q in (0.5, 0.25):
        worlds = _joint_from_independent(
            {
                "wr1": {"a1": 1.0},
                "bn1": {"a2": q, "h8": 1.0 - q},
            }
        )
        worlds = _joint_classical_move(worlds, "wr1", "a1", "a4")

        for present in (True, False):
            board = _empty_board()
            rook = _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr1")
            blocker = _add_piece(
                board,
                PieceType.KNIGHT,
                Color.BLACK,
                "a2",
                piece_id="bn1",
                branches={
                    Position.from_algebraic("a2"): q,
                    Position.from_algebraic("h8"): 1.0 - q,
                },
            )
            engine = QuantumChessEngine(board)
            assert engine.classical_move("wr1", Position.from_algebraic("a1"), Position.from_algebraic("a4")).success
            _assert_marginals_close(_piece_marginal(rook), _joint_marginal(worlds, "wr1"))

            events: List[str] = []
            engine._apply_observation(blocker, Position.from_algebraic("a2"), present, events)
            expected = _joint_marginal(_joint_condition(worlds, "bn1", "a2", present), "wr1")
            _assert_marginals_close(_piece_marginal(rook), expected)
            engine.validate_state()


def test_split_with_different_blockers_matches_brute_force_support() -> None:
    worlds = _joint_from_independent(
        {
            "wr1": {"a1": 1.0},
            "bb1": {"a2": 0.5, "h8": 0.5},
            "bn1": {"b1": 0.5, "g8": 0.5},
        }
    )
    worlds = _joint_split_move(worlds, "wr1", "a1", "a4", "d1")

    for obs_piece_id, obs_sq in (("bb1", "a2"), ("bn1", "b1")):
        for present in (True, False):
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
            _add_piece(
                board,
                PieceType.KNIGHT,
                Color.BLACK,
                "b1",
                piece_id="bn1",
                branches={
                    Position.from_algebraic("b1"): 0.5,
                    Position.from_algebraic("g8"): 0.5,
                },
            )
            engine = QuantumChessEngine(board)
            outcome = engine.split_move(
                "wr1",
                Position.from_algebraic("a1"),
                Position.from_algebraic("a4"),
                Position.from_algebraic("d1"),
            )
            assert outcome.success
            assert len(board.entanglement_rules) == 2
            _assert_marginals_close(_piece_marginal(rook), _joint_marginal(worlds, "wr1"))

            obs_piece = board.get_piece(obs_piece_id)
            assert obs_piece is not None
            events: List[str] = []
            engine._apply_observation(obs_piece, Position.from_algebraic(obs_sq), present, events)

            expected = _joint_marginal(_joint_condition(worlds, obs_piece_id, obs_sq, present), "wr1")
            assert set(_piece_marginal(rook).keys()) == set(expected.keys())
            engine.validate_state()


def test_split_with_same_blocker_on_different_squares_preserves_source_branch() -> None:
    worlds = _joint_from_independent(
        {
            "wr1": {"a1": 1.0},
            "bn1": {"a2": 0.5, "b1": 0.5},
        }
    )
    worlds = _joint_split_move(worlds, "wr1", "a1", "a4", "d1")

    for present in (True, False):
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
                Position.from_algebraic("b1"): 0.5,
            },
        )
        engine = QuantumChessEngine(board)
        outcome = engine.split_move(
            "wr1",
            Position.from_algebraic("a1"),
            Position.from_algebraic("a4"),
            Position.from_algebraic("d1"),
        )
        assert outcome.success
        assert len(board.entanglement_rules) == 2
        _assert_marginals_close(_piece_marginal(rook), _joint_marginal(worlds, "wr1"))

        events: List[str] = []
        engine._apply_observation(knight, Position.from_algebraic("a2"), present, events)

        expected = _joint_marginal(_joint_condition(worlds, "bn1", "a2", present), "wr1")
        assert set(_piece_marginal(rook).keys()) == set(expected.keys())
        assert rook.probability_at(Position.from_algebraic("a1")) > 0.0
        engine.validate_state()


def test_split_with_same_blocker_on_same_square_matches_brute_force_exact() -> None:
    worlds = _joint_from_independent(
        {
            "wr1": {"a1": 1.0},
            "bn1": {"a2": 0.5, "h8": 0.5},
        }
    )
    worlds = _joint_split_move(worlds, "wr1", "a1", "a4", "a5")

    for present in (True, False):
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
                Position.from_algebraic("h8"): 0.5,
            },
        )
        engine = QuantumChessEngine(board)
        outcome = engine.split_move(
            "wr1",
            Position.from_algebraic("a1"),
            Position.from_algebraic("a4"),
            Position.from_algebraic("a5"),
        )
        assert outcome.success
        assert len(board.entanglement_rules) == 3

        events: List[str] = []
        engine._apply_observation(knight, Position.from_algebraic("a2"), present, events)
        expected = _joint_marginal(_joint_condition(worlds, "bn1", "a2", present), "wr1")
        _assert_marginals_close(_piece_marginal(rook), expected)
        engine.validate_state()


def test_moved_blocker_retargets_on_relocation_and_matches_brute_force() -> None:
    worlds = _joint_from_independent(
        {
            "wr1": {"a1": 1.0},
            "bn1": {"a2": 0.5, "h8": 0.5},
        }
    )
    worlds = _joint_classical_move(worlds, "wr1", "a1", "a4")
    worlds = _joint_classical_move(worlds, "bn1", "a2", "c3")

    for obs_sq in ("c3", "h8"):
        for present in (True, False):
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
                    Position.from_algebraic("h8"): 0.5,
                },
            )
            engine = QuantumChessEngine(board)
            assert engine.classical_move("wr1", Position.from_algebraic("a1"), Position.from_algebraic("a4")).success
            assert engine.classical_move("bn1", Position.from_algebraic("a2"), Position.from_algebraic("c3")).success
            assert len(board.entanglement_rules) == 2

            events: List[str] = []
            engine._apply_observation(knight, Position.from_algebraic(obs_sq), present, events)
            expected = _joint_marginal(_joint_condition(worlds, "bn1", obs_sq, present), "wr1")
            _assert_marginals_close(_piece_marginal(rook), expected)
            engine.validate_state()


def test_moved_blocker_drops_links_on_split_merge_and_pass_through() -> None:
    # Blocker splits linked branch -> links dropped.
    board_split = _empty_board()
    _add_piece(board_split, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr1")
    _add_piece(
        board_split,
        PieceType.KNIGHT,
        Color.BLACK,
        "a2",
        piece_id="bn1",
        branches={
            Position.from_algebraic("a2"): 0.5,
            Position.from_algebraic("h8"): 0.5,
        },
    )
    eng_split = QuantumChessEngine(board_split)
    assert eng_split.classical_move("wr1", Position.from_algebraic("a1"), Position.from_algebraic("a4")).success
    assert eng_split.split_move(
        "bn1",
        Position.from_algebraic("a2"),
        Position.from_algebraic("b4"),
        Position.from_algebraic("c3"),
    ).success
    assert board_split.entanglement_rules == []

    # Blocker explicit merge onto linked square -> links dropped.
    board_merge = _empty_board()
    rook_m = _add_piece(board_merge, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr1")
    knight_m = _add_piece(
        board_merge,
        PieceType.KNIGHT,
        Color.BLACK,
        "a2",
        piece_id="bn1",
        branches={
            Position.from_algebraic("a2"): 0.25,
            Position.from_algebraic("c3"): 0.25,
            Position.from_algebraic("h8"): 0.5,
        },
    )
    eng_merge = QuantumChessEngine(board_merge)
    assert eng_merge.classical_move("wr1", Position.from_algebraic("a1"), Position.from_algebraic("a4")).success
    assert eng_merge.merge_move(
        "bn1",
        Position.from_algebraic("a2"),
        Position.from_algebraic("c3"),
        Position.from_algebraic("a2"),
    ).success
    assert board_merge.entanglement_rules == []
    events_m: List[str] = []
    eng_merge._apply_observation(knight_m, Position.from_algebraic("a2"), True, events_m)
    assert rook_m.probability_at(Position.from_algebraic("a4")) == 0.75

    # Blocker implicit merge onto linked square -> links dropped.
    board_imp = _empty_board()
    rook_i = _add_piece(board_imp, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr1")
    knight_i = _add_piece(
        board_imp,
        PieceType.KNIGHT,
        Color.BLACK,
        "a2",
        piece_id="bn1",
        branches={
            Position.from_algebraic("a2"): 0.25,
            Position.from_algebraic("c3"): 0.25,
            Position.from_algebraic("h8"): 0.5,
        },
    )
    eng_imp = QuantumChessEngine(board_imp)
    assert eng_imp.classical_move("wr1", Position.from_algebraic("a1"), Position.from_algebraic("a4")).success
    assert eng_imp.classical_move("bn1", Position.from_algebraic("c3"), Position.from_algebraic("a2")).success
    assert board_imp.entanglement_rules == []
    events_i: List[str] = []
    eng_imp._apply_observation(knight_i, Position.from_algebraic("a2"), True, events_i)
    assert rook_i.probability_at(Position.from_algebraic("a4")) == 0.75

    # Blocker divides via pass-through -> old links on blocker@a2 dropped.
    board_pt = _empty_board()
    rook_pt = _add_piece(board_pt, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr1")
    blocker_rook = _add_piece(
        board_pt,
        PieceType.ROOK,
        Color.BLACK,
        "a2",
        piece_id="br1",
        branches={
            Position.from_algebraic("a2"): 0.5,
            Position.from_algebraic("h8"): 0.5,
        },
    )
    _add_piece(
        board_pt,
        PieceType.KNIGHT,
        Color.WHITE,
        "c2",
        piece_id="wn1",
        branches={
            Position.from_algebraic("c2"): 0.5,
            Position.from_algebraic("g6"): 0.5,
        },
    )
    eng_pt = QuantumChessEngine(board_pt)
    assert eng_pt.classical_move("wr1", Position.from_algebraic("a1"), Position.from_algebraic("a4")).success
    assert eng_pt.classical_move("br1", Position.from_algebraic("a2"), Position.from_algebraic("e2")).success
    assert not any(
        rule.trigger_piece_id == "br1" and rule.affected_piece_id == "wr1"
        for rule in board_pt.entanglement_rules
    )
    events_pt: List[str] = []
    eng_pt._apply_observation(blocker_rook, Position.from_algebraic("a2"), False, events_pt)
    assert rook_pt.probability_at(Position.from_algebraic("a1")) == 0.5
    assert rook_pt.probability_at(Position.from_algebraic("a4")) == 0.5


def test_moved_mover_retargets_and_drops_links_across_move_types() -> None:
    # Mover relocates pass branch a4 -> d4 and blocked branch a1 -> d1.
    worlds = _joint_from_independent(
        {
            "wr1": {"a1": 1.0},
            "bn1": {"a2": 0.5, "h8": 0.5},
        }
    )
    worlds = _joint_classical_move(worlds, "wr1", "a1", "a4")
    worlds = _joint_classical_move(worlds, "wr1", "a4", "d4")
    worlds = _joint_classical_move(worlds, "wr1", "a1", "d1")

    for present in (True, False):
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
                Position.from_algebraic("h8"): 0.5,
            },
        )
        engine = QuantumChessEngine(board)
        assert engine.classical_move("wr1", Position.from_algebraic("a1"), Position.from_algebraic("a4")).success
        board.turn = Color.WHITE
        assert engine.classical_move("wr1", Position.from_algebraic("a4"), Position.from_algebraic("d4")).success
        board.turn = Color.WHITE
        assert engine.classical_move("wr1", Position.from_algebraic("a1"), Position.from_algebraic("d1")).success
        assert len(board.entanglement_rules) == 2

        events: List[str] = []
        engine._apply_observation(knight, Position.from_algebraic("a2"), present, events)
        expected = _joint_marginal(_joint_condition(worlds, "bn1", "a2", present), "wr1")
        _assert_marginals_close(_piece_marginal(rook), expected)
        engine.validate_state()

    # Mover implicit merge onto linked source branch drops source link while keeping pass link.
    board_m = _empty_board()
    rook_m = _add_piece(
        board_m,
        PieceType.ROOK,
        Color.WHITE,
        "a1",
        piece_id="wr1",
        branches={
            Position.from_algebraic("a1"): 0.5,
            Position.from_algebraic("h1"): 0.5,
        },
    )
    knight_m = _add_piece(
        board_m,
        PieceType.KNIGHT,
        Color.BLACK,
        "a2",
        piece_id="bn1",
        branches={
            Position.from_algebraic("a2"): 0.5,
            Position.from_algebraic("h8"): 0.5,
        },
    )
    eng_m = QuantumChessEngine(board_m)
    assert eng_m.classical_move("wr1", Position.from_algebraic("a1"), Position.from_algebraic("a4")).success
    board_m.turn = Color.WHITE
    assert eng_m.classical_move("wr1", Position.from_algebraic("h1"), Position.from_algebraic("a1")).success
    assert len(board_m.entanglement_rules) == 1
    assert board_m.entanglement_rules[0].affected_square == Position.from_algebraic("a4")
    events_m: List[str] = []
    eng_m._apply_observation(knight_m, Position.from_algebraic("a2"), False, events_m)
    assert rook_m.probability_at(Position.from_algebraic("a1")) == 0.75
    assert rook_m.probability_at(Position.from_algebraic("a4")) == 0.25


def test_moved_blocker_pawn_tracks_links_through_promotion_and_en_passant() -> None:
    # Blocker pawn relocates to back rank and auto-promotes: link follows both square and id.
    for present in (True, False):
        board = _empty_board()
        rook = _add_piece(board, PieceType.ROOK, Color.WHITE, "a2", piece_id="wr1")
        _add_piece(
            board,
            PieceType.PAWN,
            Color.BLACK,
            "b2",
            piece_id="bp1",
            branches={
                Position.from_algebraic("b2"): 0.5,
                Position.from_algebraic("g7"): 0.5,
            },
        )
        engine = QuantumChessEngine(board)
        assert engine.classical_move("wr1", Position.from_algebraic("a2"), Position.from_algebraic("d2")).success
        promo = engine.classical_move("bp1", Position.from_algebraic("b2"), Position.from_algebraic("b1"))
        assert promo.success and promo.promoted_piece_id is not None
        promoted_queen = board.get_piece(promo.promoted_piece_id)
        assert promoted_queen is not None
        assert len(board.entanglement_rules) == 2

        events: List[str] = []
        engine._apply_observation(promoted_queen, Position.from_algebraic("b1"), present, events)
        if present:
            assert rook.probability_at(Position.from_algebraic("a2")) == 1.0
        else:
            assert rook.probability_at(Position.from_algebraic("d2")) == 1.0
        engine.validate_state()

    # Blocker pawn double-pushes (retargets link) and is observed via en passant capture.
    for defender_present in (True, False):
        board_ep = _empty_board()
        rook_ep = _add_piece(board_ep, PieceType.ROOK, Color.WHITE, "c7", piece_id="wr1")
        _add_piece(board_ep, PieceType.PAWN, Color.WHITE, "e5", piece_id="wp1")
        _add_piece(
            board_ep,
            PieceType.PAWN,
            Color.BLACK,
            "d7",
            piece_id="bp1",
            branches={
                Position.from_algebraic("d7"): 0.5,
                Position.from_algebraic("a7"): 0.5,
            },
        )
        engine_ep = QuantumChessEngine(board_ep, sampler=ScriptedSampler([True, defender_present]))
        assert engine_ep.classical_move("wr1", Position.from_algebraic("c7"), Position.from_algebraic("f7")).success
        assert engine_ep.classical_move("bp1", Position.from_algebraic("d7"), Position.from_algebraic("d5")).success
        assert len(board_ep.entanglement_rules) == 2

        ep_capture = engine_ep.capture("wp1", Position.from_algebraic("e5"), Position.from_algebraic("d6"))
        assert ep_capture.success
        assert ep_capture.capture_succeeded is defender_present
        if defender_present:
            assert rook_ep.probability_at(Position.from_algebraic("c7")) == 1.0
        else:
            assert rook_ep.probability_at(Position.from_algebraic("f7")) == 1.0
        engine_ep.validate_state()


def test_sequential_pass_through_and_mover_split_merge_link_lifecycle() -> None:
    # Sequential pass-through from the blocked source branch:
    # wr1 a1->a4 over bn1@a2, then wr1 a1->d1 over bb1@b1.
    worlds = _joint_from_independent(
        {
            "wr1": {"a1": 1.0},
            "bn1": {"a2": 0.5, "h8": 0.5},
            "bb1": {"b1": 0.5, "g8": 0.5},
        }
    )
    worlds = _joint_classical_move(worlds, "wr1", "a1", "a4")
    worlds = _joint_classical_move(worlds, "wr1", "a1", "d1")

    for obs_piece_id, obs_sq, present in (
        ("bb1", "b1", True),
        ("bb1", "b1", False),
        ("bn1", "a2", True),
    ):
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
        _add_piece(
            board,
            PieceType.BISHOP,
            Color.BLACK,
            "b1",
            piece_id="bb1",
            branches={
                Position.from_algebraic("b1"): 0.5,
                Position.from_algebraic("g8"): 0.5,
            },
        )
        engine = QuantumChessEngine(board)
        assert engine.classical_move("wr1", Position.from_algebraic("a1"), Position.from_algebraic("a4")).success
        board.turn = Color.WHITE
        assert engine.classical_move("wr1", Position.from_algebraic("a1"), Position.from_algebraic("d1")).success
        # Old link on wr1@a1 from bn1@a2 was dropped when wr1@a1 divided via pass-through.
        assert not any(
            r.trigger_piece_id == "bn1" and r.affected_square == Position.from_algebraic("a1")
            for r in board.entanglement_rules
        )

        obs_piece = board.get_piece(obs_piece_id)
        assert obs_piece is not None
        events: List[str] = []
        engine._apply_observation(obs_piece, Position.from_algebraic(obs_sq), present, events)
        expected = _joint_marginal(_joint_condition(worlds, obs_piece_id, obs_sq, present), "wr1")
        assert set(_piece_marginal(rook).keys()) == set(expected.keys())
        engine.validate_state()

    # Mover splits its linked a4 branch: link on a4 drops, link on a1 stays.
    board_sp = _empty_board()
    rook_sp = _add_piece(board_sp, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr1")
    knight_sp = _add_piece(
        board_sp,
        PieceType.KNIGHT,
        Color.BLACK,
        "a2",
        piece_id="bn1",
        branches={
            Position.from_algebraic("a2"): 0.5,
            Position.from_algebraic("h8"): 0.5,
        },
    )
    eng_sp = QuantumChessEngine(board_sp)
    assert eng_sp.classical_move("wr1", Position.from_algebraic("a1"), Position.from_algebraic("a4")).success
    board_sp.turn = Color.WHITE
    assert eng_sp.split_move(
        "wr1",
        Position.from_algebraic("a4"),
        Position.from_algebraic("d4"),
        Position.from_algebraic("a6"),
    ).success
    assert len(board_sp.entanglement_rules) == 1
    assert board_sp.entanglement_rules[0].affected_square == Position.from_algebraic("a1")
    events_sp: List[str] = []
    eng_sp._apply_observation(knight_sp, Position.from_algebraic("a2"), False, events_sp)
    assert rook_sp.probability_at(Position.from_algebraic("a1")) == 0.0
    assert rook_sp.probability_at(Position.from_algebraic("d4")) == 0.5
    assert rook_sp.probability_at(Position.from_algebraic("a6")) == 0.5

    # Mover explicit merge drops links on merged branches while keeping unrelated branch links.
    board_mg = _empty_board()
    _add_piece(
        board_mg,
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
        board_mg,
        PieceType.KNIGHT,
        Color.BLACK,
        "a2",
        piece_id="bn1",
        branches={
            Position.from_algebraic("a2"): 0.5,
            Position.from_algebraic("h8"): 0.5,
        },
    )
    eng_mg = QuantumChessEngine(board_mg)
    assert eng_mg.classical_move("wr1", Position.from_algebraic("a1"), Position.from_algebraic("a4")).success
    board_mg.turn = Color.WHITE
    assert eng_mg.merge_move(
        "wr1",
        Position.from_algebraic("a1"),
        Position.from_algebraic("h1"),
        Position.from_algebraic("d1"),
    ).success
    assert len(board_mg.entanglement_rules) == 1
    assert board_mg.entanglement_rules[0].affected_square == Position.from_algebraic("a4")


def test_split_castling_links_king_and_rook_exact_brute_force() -> None:
    # Exact joint worlds after white kingside split castling e1 -> g1 | d1 with rook h1 -> f1 | h1.
    worlds = {
        (("wk", "g1"), ("wr", "f1")): 0.5,
        (("wk", "d1"), ("wr", "h1")): 0.5,
    }

    for obs_piece_id, obs_sq in (("wk", "g1"), ("wk", "d1"), ("wr", "f1"), ("wr", "h1")):
        for present in (True, False):
            board = _empty_board()
            king = _add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
            rook = _add_piece(board, PieceType.ROOK, Color.WHITE, "h1", piece_id="wr")
            _add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
            engine = QuantumChessEngine(board)

            outcome = engine.split_move(
                "wk",
                Position.from_algebraic("e1"),
                Position.from_algebraic("g1"),
                Position.from_algebraic("d1"),
            )
            assert outcome.success
            assert board.entanglement_rules

            obs_piece = board.get_piece(obs_piece_id)
            assert obs_piece is not None
            events: List[str] = []
            engine._apply_observation(obs_piece, Position.from_algebraic(obs_sq), present, events)

            cond = _joint_condition(worlds, obs_piece_id, obs_sq, present)
            _assert_marginals_close(_piece_marginal(king), _joint_marginal(cond, "wk"))
            _assert_marginals_close(_piece_marginal(rook), _joint_marginal(cond, "wr"))
            assert board.entanglement_rules == []
            engine.validate_state()

    # Follow-up relocation of a split-castled rook branch keeps the link intact.
    moved_worlds = _joint_classical_move(worlds, "wr", "f1", "f4")
    for present in (True, False):
        board = _empty_board()
        king = _add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
        rook = _add_piece(board, PieceType.ROOK, Color.WHITE, "h1", piece_id="wr")
        _add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
        engine = QuantumChessEngine(board)
        assert engine.split_move(
            "wk",
            Position.from_algebraic("e1"),
            Position.from_algebraic("g1"),
            Position.from_algebraic("d1"),
        ).success
        board.turn = Color.WHITE
        assert engine.classical_move("wr", Position.from_algebraic("f1"), Position.from_algebraic("f4")).success

        events: List[str] = []
        engine._apply_observation(rook, Position.from_algebraic("f4"), present, events)
        cond = _joint_condition(moved_worlds, "wr", "f4", present)
        _assert_marginals_close(_piece_marginal(king), _joint_marginal(cond, "wk"))
        _assert_marginals_close(_piece_marginal(rook), _joint_marginal(cond, "wr"))
        engine.validate_state()


def test_double_split_castling_links_king_and_both_rooks_exact_brute_force() -> None:
    worlds = {
        (("wk", "c1"), ("wr_k", "h1"), ("wr_q", "d1")): 0.5,
        (("wk", "g1"), ("wr_k", "f1"), ("wr_q", "a1")): 0.5,
    }

    for obs_piece_id, obs_sq in (
        ("wk", "c1"),
        ("wk", "g1"),
        ("wr_q", "d1"),
        ("wr_q", "a1"),
        ("wr_k", "f1"),
        ("wr_k", "h1"),
    ):
        for present in (True, False):
            board = _empty_board()
            king = _add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
            rook_q = _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr_q")
            rook_k = _add_piece(board, PieceType.ROOK, Color.WHITE, "h1", piece_id="wr_k")
            _add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
            engine = QuantumChessEngine(board)

            outcome = engine.split_move(
                "wk",
                Position.from_algebraic("e1"),
                Position.from_algebraic("c1"),
                Position.from_algebraic("g1"),
            )
            assert outcome.success
            assert board.entanglement_rules

            obs_piece = board.get_piece(obs_piece_id)
            assert obs_piece is not None
            events: List[str] = []
            engine._apply_observation(obs_piece, Position.from_algebraic(obs_sq), present, events)

            cond = _joint_condition(worlds, obs_piece_id, obs_sq, present)
            _assert_marginals_close(_piece_marginal(king), _joint_marginal(cond, "wk"))
            _assert_marginals_close(_piece_marginal(rook_q), _joint_marginal(cond, "wr_q"))
            _assert_marginals_close(_piece_marginal(rook_k), _joint_marginal(cond, "wr_k"))
            assert board.entanglement_rules == []
            engine.validate_state()

    # Even if the king later splits one of its castling branches, the two rooks stay linked.
    board = _empty_board()
    _add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    rook_q = _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr_q")
    rook_k = _add_piece(board, PieceType.ROOK, Color.WHITE, "h1", piece_id="wr_k")
    _add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
    engine = QuantumChessEngine(board)
    assert engine.split_move(
        "wk",
        Position.from_algebraic("e1"),
        Position.from_algebraic("c1"),
        Position.from_algebraic("g1"),
    ).success
    board.turn = Color.WHITE
    assert engine.split_move(
        "wk",
        Position.from_algebraic("c1"),
        Position.from_algebraic("b1"),
        Position.from_algebraic("c2"),
    ).success

    events: List[str] = []
    engine._apply_observation(rook_q, Position.from_algebraic("d1"), False, events)
    assert rook_q.probability_at(Position.from_algebraic("a1")) == 1.0
    assert rook_k.probability_at(Position.from_algebraic("f1")) == 1.0
    engine.validate_state()


def test_split_castling_links_survive_snapshot_roundtrip_and_capture() -> None:
    for defender_present in (True, False):
        board = _empty_board()
        _add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
        _add_piece(board, PieceType.ROOK, Color.WHITE, "h1", piece_id="wr")
        _add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
        _add_piece(board, PieceType.ROOK, Color.BLACK, "f8", piece_id="br")
        engine = QuantumChessEngine(board)

        assert engine.split_move(
            "wk",
            Position.from_algebraic("e1"),
            Position.from_algebraic("g1"),
            Position.from_algebraic("d1"),
        ).success

        # Round-trip through replay snapshot serialization using existing EntanglementRule format.
        restored_board = deserialize_quantum_board(serialize_quantum_board(board))
        restored_engine = QuantumChessEngine(
            restored_board,
            sampler=ScriptedSampler([True, defender_present]),
        )

        # Black rook captures white rook on f1; king must settle to match.
        cap = restored_engine.capture("br", Position.from_algebraic("f8"), Position.from_algebraic("f1"))
        assert cap.success
        assert cap.capture_succeeded is defender_present

        restored_king = restored_board.get_piece("wk")
        restored_rook = restored_board.get_piece("wr")
        assert restored_king is not None and restored_rook is not None
        if defender_present:
            assert restored_rook.is_eliminated()
            assert restored_king.probability_at(Position.from_algebraic("g1")) == 1.0
        else:
            assert restored_rook.probability_at(Position.from_algebraic("h1")) == 1.0
            assert restored_king.probability_at(Position.from_algebraic("d1")) == 1.0
        restored_engine.validate_state()


def test_same_blocker_on_two_path_squares_summing_to_one_is_illegal_and_unlisted() -> None:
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
            Position.from_algebraic("a3"): 0.5,
        },
    )
    _add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    _add_piece(board, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
    engine = QuantumChessEngine(board, _record_history=False)
    before = engine.board.copy()

    # Classical and split moves across a2+a3 must be rejected cleanly without mutating state.
    regular = engine.classical_move("wr1", Position.from_algebraic("a1"), Position.from_algebraic("a5"))
    assert regular.success is False
    assert engine.board == before

    split = engine.split_move(
        "wr1",
        Position.from_algebraic("a1"),
        Position.from_algebraic("a5"),
        Position.from_algebraic("d1"),
    )
    assert split.success is False
    assert engine.board == before

    # Prechecks and enumerate_legal_actions must not list any move over a2+a3 to a5.
    assert Position.from_algebraic("a5") not in engine.legal_regular_targets("wr1", Position.from_algebraic("a1"))["moves"]
    assert Position.from_algebraic("a5") not in engine.legal_split_targets("wr1", Position.from_algebraic("a1"))
    actions = enumerate_legal_actions(engine)
    assert not any(
        a.piece_id == rook.piece_id
        and (a.target == Position.from_algebraic("a5") or a.secondary == Position.from_algebraic("a5"))
        for a in actions
    )
    # Every listed action must succeed when applied.
    for action in actions:
        probe = engine.clone_for_simulation(ScriptedSampler([True, True, True, True]))
        assert apply_action(probe, action).success, f"Listed action rejected: {action}"

    # Capture over two squares of one blocker summing to 1.0 must also be unlisted.
    board_cap = _empty_board()
    _add_piece(board_cap, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr1")
    _add_piece(
        board_cap,
        PieceType.KNIGHT,
        Color.BLACK,
        "a2",
        piece_id="bn1",
        branches={
            Position.from_algebraic("a2"): 0.5,
            Position.from_algebraic("a3"): 0.5,
        },
    )
    _add_piece(board_cap, PieceType.PAWN, Color.BLACK, "a5", piece_id="bp1")
    _add_piece(board_cap, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    _add_piece(board_cap, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
    eng_cap = QuantumChessEngine(board_cap)
    assert Position.from_algebraic("a5") not in eng_cap.legal_regular_targets("wr1", Position.from_algebraic("a1"))["captures"]
    assert not any(
        a.piece_id == "wr1" and a.target == Position.from_algebraic("a5")
        for a in enumerate_legal_actions(eng_cap)
    )


def test_same_blocker_on_two_path_squares_matches_brute_force_exact() -> None:
    # 3-branch blocker: a2 (0.25), a3 (0.25), h8 (0.5). Clear prob = 1 - (0.25 + 0.25) = 0.5.
    worlds = _joint_from_independent(
        {
            "wr1": {"a1": 1.0},
            "bn1": {"a2": 0.25, "a3": 0.25, "h8": 0.5},
        }
    )
    worlds = _joint_classical_move(worlds, "wr1", "a1", "a5")

    for obs_sq in ("a2", "a3", "h8"):
        for present in (True, False):
            board = _empty_board()
            rook = _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr1")
            knight = _add_piece(
                board,
                PieceType.KNIGHT,
                Color.BLACK,
                "a2",
                piece_id="bn1",
                branches={
                    Position.from_algebraic("a2"): 0.25,
                    Position.from_algebraic("a3"): 0.25,
                    Position.from_algebraic("h8"): 0.5,
                },
            )
            engine = QuantumChessEngine(board)
            assert engine.classical_move("wr1", Position.from_algebraic("a1"), Position.from_algebraic("a5")).success
            _assert_marginals_close(_piece_marginal(rook), _joint_marginal(worlds, "wr1"))

            events: List[str] = []
            engine._apply_observation(knight, Position.from_algebraic(obs_sq), present, events)
            expected = _joint_marginal(_joint_condition(worlds, "bn1", obs_sq, present), "wr1")
            if present or obs_sq == "h8":
                _assert_marginals_close(_piece_marginal(rook), expected)
            else:
                assert set(_piece_marginal(rook).keys()) == set(expected.keys())
                # Observing the second on-path square absent settles knight to h8 and rook to a5.
                other_on_path = "a3" if obs_sq == "a2" else "a2"
                engine._apply_observation(knight, Position.from_algebraic(other_on_path), False, events)
                _assert_marginals_close(_piece_marginal(rook), {"a5": 1.0})
            engine.validate_state()

    # 4-branch blocker: a2 (0.25), a3 (0.25), g7 (0.25), h8 (0.25).
    worlds4 = _joint_from_independent(
        {
            "wr1": {"a1": 1.0},
            "bn1": {"a2": 0.25, "a3": 0.25, "g7": 0.25, "h8": 0.25},
        }
    )
    worlds4 = _joint_classical_move(worlds4, "wr1", "a1", "a5")
    for obs_sq in ("a2", "a3", "g7", "h8"):
        for present in (True, False):
            board = _empty_board()
            rook = _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr1")
            knight = _add_piece(
                board,
                PieceType.KNIGHT,
                Color.BLACK,
                "a2",
                piece_id="bn1",
                branches={
                    Position.from_algebraic("a2"): 0.25,
                    Position.from_algebraic("a3"): 0.25,
                    Position.from_algebraic("g7"): 0.25,
                    Position.from_algebraic("h8"): 0.25,
                },
            )
            engine = QuantumChessEngine(board)
            assert engine.classical_move("wr1", Position.from_algebraic("a1"), Position.from_algebraic("a5")).success
            _assert_marginals_close(_piece_marginal(rook), _joint_marginal(worlds4, "wr1"))

            events: List[str] = []
            engine._apply_observation(knight, Position.from_algebraic(obs_sq), present, events)
            expected = _joint_marginal(_joint_condition(worlds4, "bn1", obs_sq, present), "wr1")
            if present:
                _assert_marginals_close(_piece_marginal(rook), expected)
            else:
                assert set(_piece_marginal(rook).keys()) == set(expected.keys())
            engine.validate_state()


def test_same_blocker_on_two_path_squares_in_split_and_mixed_multi_blocker() -> None:
    # Split move where one path crosses two branches of one blocker: 0.5 * (1 - 0.5) = 0.25.
    split_worlds = _joint_from_independent(
        {
            "wr1": {"a1": 1.0},
            "bn1": {"a2": 0.25, "a3": 0.25, "h8": 0.5},
        }
    )
    split_worlds = _joint_split_move(split_worlds, "wr1", "a1", "a5", "d1")
    for obs_sq in ("a2", "a3", "h8"):
        for present in (True, False):
            board = _empty_board()
            rook = _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr1")
            knight = _add_piece(
                board,
                PieceType.KNIGHT,
                Color.BLACK,
                "a2",
                piece_id="bn1",
                branches={
                    Position.from_algebraic("a2"): 0.25,
                    Position.from_algebraic("a3"): 0.25,
                    Position.from_algebraic("h8"): 0.5,
                },
            )
            engine = QuantumChessEngine(board)
            assert engine.split_move(
                "wr1",
                Position.from_algebraic("a1"),
                Position.from_algebraic("a5"),
                Position.from_algebraic("d1"),
            ).success
            _assert_marginals_close(_piece_marginal(rook), _joint_marginal(split_worlds, "wr1"))

            events: List[str] = []
            engine._apply_observation(knight, Position.from_algebraic(obs_sq), present, events)
            expected = _joint_marginal(_joint_condition(split_worlds, "bn1", obs_sq, present), "wr1")
            assert set(_piece_marginal(rook).keys()) == set(expected.keys())
            engine.validate_state()

    # Split threshold edge: a2=0.4, a3=0.4, h8=0.2 -> clear=0.2, split pass=0.10 < 0.125 (illegal),
    # while classical pass=0.20 >= 0.125 (legal). Naive product 0.5*0.6*0.6=0.18 wrongly allowed split.
    board_edge = _empty_board()
    _add_piece(board_edge, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr1")
    _add_piece(
        board_edge,
        PieceType.KNIGHT,
        Color.BLACK,
        "a2",
        piece_id="bn1",
        branches={
            Position.from_algebraic("a2"): 0.4,
            Position.from_algebraic("a3"): 0.4,
            Position.from_algebraic("h8"): 0.2,
        },
    )
    _add_piece(board_edge, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    _add_piece(board_edge, PieceType.KING, Color.BLACK, "e8", piece_id="bk")
    eng_edge = QuantumChessEngine(board_edge)
    assert Position.from_algebraic("a5") not in eng_edge.legal_split_targets("wr1", Position.from_algebraic("a1"))
    assert Position.from_algebraic("a5") in eng_edge.legal_regular_targets("wr1", Position.from_algebraic("a1"))["moves"]
    assert not eng_edge.split_move(
        "wr1",
        Position.from_algebraic("a1"),
        Position.from_algebraic("a5"),
        Position.from_algebraic("d1"),
    ).success
    for action in enumerate_legal_actions(eng_edge):
        probe = eng_edge.clone_for_simulation(ScriptedSampler([True, True, True, True]))
        assert apply_action(probe, action).success, f"Listed action rejected: {action}"

    # Mixed blockers: bn1 on a2 (0.25) + a3 (0.25) and bb1 on a4 (0.5).
    # Pass prob = (1 - 0.5) * (1 - 0.5) = 0.25.
    mixed_worlds = _joint_from_independent(
        {
            "wr1": {"a1": 1.0},
            "bn1": {"a2": 0.25, "a3": 0.25, "h8": 0.5},
            "bb1": {"a4": 0.5, "g8": 0.5},
        }
    )
    mixed_worlds = _joint_classical_move(mixed_worlds, "wr1", "a1", "a6")
    for obs_pid, obs_sq in (("bn1", "a2"), ("bn1", "a3"), ("bn1", "h8"), ("bb1", "a4"), ("bb1", "g8")):
        for present in (True, False):
            board = _empty_board()
            rook = _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr1")
            _add_piece(
                board,
                PieceType.KNIGHT,
                Color.BLACK,
                "a2",
                piece_id="bn1",
                branches={
                    Position.from_algebraic("a2"): 0.25,
                    Position.from_algebraic("a3"): 0.25,
                    Position.from_algebraic("h8"): 0.5,
                },
            )
            _add_piece(
                board,
                PieceType.BISHOP,
                Color.BLACK,
                "a4",
                piece_id="bb1",
                branches={
                    Position.from_algebraic("a4"): 0.5,
                    Position.from_algebraic("g8"): 0.5,
                },
            )
            engine = QuantumChessEngine(board)
            assert engine.classical_move("wr1", Position.from_algebraic("a1"), Position.from_algebraic("a6")).success
            _assert_marginals_close(_piece_marginal(rook), _joint_marginal(mixed_worlds, "wr1"))

            obs_piece = board.get_piece(obs_pid)
            assert obs_piece is not None
            events: List[str] = []
            engine._apply_observation(obs_piece, Position.from_algebraic(obs_sq), present, events)
            expected = _joint_marginal(_joint_condition(mixed_worlds, obs_pid, obs_sq, present), "wr1")
            assert set(_piece_marginal(rook).keys()) == set(expected.keys())
            engine.validate_state()


def test_split_drops_old_branch_links_even_when_source_keeps_blocked_mass() -> None:
    board = _empty_board(turn=Color.WHITE)
    white_rook = _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr1")
    black_rook = _add_piece(
        board,
        PieceType.ROOK,
        Color.BLACK,
        "a2",
        piece_id="br1",
        branches={
            Position.from_algebraic("a2"): 0.5,
            Position.from_algebraic("h3"): 0.5,
        },
    )
    _add_piece(
        board,
        PieceType.KNIGHT,
        Color.BLACK,
        "b2",
        piece_id="bn1",
        branches={
            Position.from_algebraic("b2"): 0.5,
            Position.from_algebraic("h8"): 0.5,
        },
    )
    _add_piece(board, PieceType.KING, Color.WHITE, "h2", piece_id="wk")
    _add_piece(board, PieceType.KING, Color.BLACK, "g6", piece_id="bk")
    engine = QuantumChessEngine(board)

    pass_through = engine.classical_move(
        "wr1",
        Position.from_algebraic("a1"),
        Position.from_algebraic("a4"),
    )
    assert pass_through.success
    _assert_marginals_close(_piece_marginal(white_rook), {"a4": 0.5, "a1": 0.5})

    # Black rook splits a2 -> e2 | a3; the e2 path crosses bn1@b2, so a2 keeps 0.125.
    split = engine.split_move(
        "br1",
        Position.from_algebraic("a2"),
        Position.from_algebraic("e2"),
        Position.from_algebraic("a3"),
    )
    assert split.success
    assert abs(black_rook.probability_at(Position.from_algebraic("a2")) - 0.125) < 1e-9

    # Observing br1 absent on a2 must not fire stale pass-through links against wr1.
    events: List[str] = []
    engine._apply_observation(black_rook, Position.from_algebraic("a2"), False, events)
    _assert_marginals_close(_piece_marginal(white_rook), {"a4": 0.5, "a1": 0.5})
    engine.validate_state()


@pytest.mark.parametrize(
    (
        "split_piece_id",
        "split_src",
        "split_t1",
        "split_t2",
        "obs_piece_id",
        "obs_sq",
        "obs_present",
        "target_piece_id",
        "expected_sq",
    ),
    [
        # Rule 1: piece_a@primary present -> remove piece_b@secondary (wk@g1 T -> remove wr@h1)
        ("wk", "d1", "c2", "d2", "wk", "g1", True, "wr", "f1"),
        # Rule 2: piece_a@primary absent -> remove piece_b@primary (wk@g1 F -> remove wr@f1)
        ("wk", "d1", "c2", "d2", "wk", "g1", False, "wr", "h1"),
        # Rule 3: piece_a@secondary present -> remove piece_b@primary (wk@d1 T -> remove wr@f1)
        ("wk", "g1", "g2", "h2", "wk", "d1", True, "wr", "h1"),
        # Rule 4: piece_a@secondary absent -> remove piece_b@secondary (wk@d1 F -> remove wr@h1)
        ("wk", "g1", "g2", "h2", "wk", "d1", False, "wr", "f1"),
        # Rule 5: piece_b@primary present -> remove piece_a@secondary (wr@f1 T -> remove wk@d1)
        ("wr", "h1", "h2", "h3", "wr", "f1", True, "wk", "g1"),
        # Rule 6: piece_b@primary absent -> remove piece_a@primary (wr@f1 F -> remove wk@g1)
        ("wr", "h1", "h2", "h3", "wr", "f1", False, "wk", "d1"),
        # Rule 7: piece_b@secondary present -> remove piece_a@primary (wr@h1 T -> remove wk@g1)
        ("wr", "f1", "f2", "f3", "wr", "h1", True, "wk", "d1"),
        # Rule 8: piece_b@secondary absent -> remove piece_a@secondary (wr@h1 F -> remove wk@d1)
        ("wr", "f1", "f2", "f3", "wr", "h1", False, "wk", "g1"),
    ],
    ids=[
        "rule1_a_primary_present",
        "rule2_a_primary_absent",
        "rule3_a_secondary_present",
        "rule4_a_secondary_absent",
        "rule5_b_primary_present",
        "rule6_b_primary_absent",
        "rule7_b_secondary_present",
        "rule8_b_secondary_absent",
    ],
)
def test_split_castling_each_paired_rule_survives_other_branch_split(
    split_piece_id: str,
    split_src: str,
    split_t1: str,
    split_t2: str,
    obs_piece_id: str,
    obs_sq: str,
    obs_present: bool,
    target_piece_id: str,
    expected_sq: str,
) -> None:
    board = _empty_board(turn=Color.WHITE)
    _add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    _add_piece(board, PieceType.ROOK, Color.WHITE, "h1", piece_id="wr")
    _add_piece(board, PieceType.KING, Color.BLACK, "a8", piece_id="bk")
    engine = QuantumChessEngine(board)

    assert engine.split_move(
        "wk",
        Position.from_algebraic("e1"),
        Position.from_algebraic("g1"),
        Position.from_algebraic("d1"),
    ).success
    assert engine.classical_move(
        "bk",
        Position.from_algebraic("a8"),
        Position.from_algebraic("a7"),
    ).success
    assert engine.split_move(
        split_piece_id,
        Position.from_algebraic(split_src),
        Position.from_algebraic(split_t1),
        Position.from_algebraic(split_t2),
    ).success

    obs_piece = board.get_piece(obs_piece_id)
    target_piece = board.get_piece(target_piece_id)
    assert obs_piece is not None and target_piece is not None
    events: List[str] = []
    engine._apply_observation(obs_piece, Position.from_algebraic(obs_sq), obs_present, events)

    _assert_marginals_close(_piece_marginal(target_piece), {expected_sq: 1.0})
    engine.validate_state()


@pytest.mark.parametrize(
    (
        "unlink_splits",
        "obs_piece_id",
        "obs_sq",
        "obs_present",
        "target_piece_id",
        "expected_sq",
    ),
    [
        (
            [("wr_q", "a1", "a2", "a3"), ("wr_q", "d1", "d2", "d3")],
            "wk",
            "g1",
            True,
            "wr_k",
            "f1",
        ),
        (
            [("wr_q", "a1", "a2", "a3"), ("wr_q", "d1", "d2", "d3")],
            "wr_k",
            "f1",
            True,
            "wk",
            "g1",
        ),
        (
            [("wr_k", "h1", "h2", "h3"), ("wr_k", "f1", "f2", "f3")],
            "wk",
            "c1",
            True,
            "wr_q",
            "d1",
        ),
        (
            [("wk", "c1", "b2", "c2"), ("wk", "g1", "g2", "h2")],
            "wr_q",
            "d1",
            True,
            "wr_k",
            "h1",
        ),
    ],
    ids=[
        "king_rook_b_from_king",
        "king_rook_b_from_rook_b",
        "king_rook_a_from_king",
        "rook_a_rook_b_from_rook_a",
    ],
)
def test_double_split_castling_each_piece_pair_survives_third_piece_unlinking(
    unlink_splits: list[tuple[str, str, str, str]],
    obs_piece_id: str,
    obs_sq: str,
    obs_present: bool,
    target_piece_id: str,
    expected_sq: str,
) -> None:
    board = _empty_board(turn=Color.WHITE)
    _add_piece(board, PieceType.KING, Color.WHITE, "e1", piece_id="wk")
    _add_piece(board, PieceType.ROOK, Color.WHITE, "a1", piece_id="wr_q")
    _add_piece(board, PieceType.ROOK, Color.WHITE, "h1", piece_id="wr_k")
    _add_piece(board, PieceType.KING, Color.BLACK, "a8", piece_id="bk")
    engine = QuantumChessEngine(board)

    assert engine.split_move(
        "wk",
        Position.from_algebraic("e1"),
        Position.from_algebraic("c1"),
        Position.from_algebraic("g1"),
    ).success

    bk_moves = [("a8", "a7"), ("a7", "a8")]
    for (bk_from, bk_to), (pid, src, t1, t2) in zip(bk_moves, unlink_splits):
        assert engine.classical_move(
            "bk",
            Position.from_algebraic(bk_from),
            Position.from_algebraic(bk_to),
        ).success
        assert engine.split_move(
            pid,
            Position.from_algebraic(src),
            Position.from_algebraic(t1),
            Position.from_algebraic(t2),
        ).success

    obs_piece = board.get_piece(obs_piece_id)
    target_piece = board.get_piece(target_piece_id)
    assert obs_piece is not None and target_piece is not None
    events: List[str] = []
    engine._apply_observation(obs_piece, Position.from_algebraic(obs_sq), obs_present, events)

    _assert_marginals_close(_piece_marginal(target_piece), {expected_sq: 1.0})
    engine.validate_state()

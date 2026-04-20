"""Shared controller catalog and bot implementations."""

from __future__ import annotations

import random
import time
from dataclasses import dataclass, field
from typing import Optional

from backend.ai.actions import apply_action, enumerate_legal_actions
from backend.ai.evaluation import (
    expected_capture_value,
    live_branch_count,
    opponent_color,
    score_position,
)
from backend.ai.models import ActionKind, AgentIdentity, BotAction, BotDecision, Color, Controller
from backend.quantum import QuantumChessEngine, RandomBernoulliSampler
from backend.state import PieceType


@dataclass(frozen=True)
class ControllerDefinition:
    """Catalog metadata shared by CLI and GUI surfaces."""

    key: str
    label: str
    kind: str
    strategy_name: str = ""
    version: str = ""


@dataclass
class HumanController:
    """Marker controller for human-operated sides."""

    color: Color
    agent_identity: AgentIdentity

    def choose_action(
        self,
        engine: QuantumChessEngine,
        legal_actions: list[BotAction],
        *,
        deadline_at_monotonic: Optional[float] = None,
    ) -> BotDecision:
        raise RuntimeError("Human controllers do not choose actions automatically.")


@dataclass
class RandomBotController:
    """Baseline bot that samples uniformly from legal actions."""

    color: Color
    agent_identity: AgentIdentity
    seed: Optional[int] = None
    max_move_time_ms: Optional[int] = None

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)

    def choose_action(
        self,
        engine: QuantumChessEngine,
        legal_actions: list[BotAction],
        *,
        deadline_at_monotonic: Optional[float] = None,
    ) -> BotDecision:
        start = time.perf_counter()
        action = self._rng.choice(list(legal_actions))
        return BotDecision(
            action=action,
            chosen_score=None,
            candidate_count=len(legal_actions),
            decision_time_ms=(time.perf_counter() - start) * 1000.0,
        )


@dataclass
class HeuristicBotController:
    """One-ply bot that scores each legal action using the agreed heuristic."""

    color: Color
    agent_identity: AgentIdentity
    seed: Optional[int] = None
    max_move_time_ms: Optional[int] = None

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)

    def choose_action(
        self,
        engine: QuantumChessEngine,
        legal_actions: list[BotAction],
        *,
        deadline_at_monotonic: Optional[float] = None,
    ) -> BotDecision:
        start = time.perf_counter()
        deadline = deadline_at_monotonic
        if deadline is None and self.max_move_time_ms is not None and self.max_move_time_ms > 0:
            deadline = start + (self.max_move_time_ms / 1000.0)

        scored_actions: list[tuple[float, BotAction]] = []

        for action in legal_actions:
            if deadline is not None and time.perf_counter() >= deadline and scored_actions:
                break

            eval_seed = self._rng.randrange(2**32)
            probe_engine = QuantumChessEngine(
                board=engine.board.copy(),
                sampler=RandomBernoulliSampler(seed=eval_seed),
            )
            outcome = apply_action(probe_engine, action)
            if not outcome.success:
                continue

            score = score_position(probe_engine, self.color)
            score += 8.0 * expected_capture_value(engine, action, self.color)
            if outcome.promoted_piece_id:
                score += 9.0
            score -= 0.5 * live_branch_count(probe_engine.board, self.color)
            scored_actions.append((score, action))

            if deadline is not None and time.perf_counter() >= deadline and scored_actions:
                break

        if not scored_actions:
            chosen_action = legal_actions[0]
            return BotDecision(
                action=chosen_action,
                chosen_score=None,
                candidate_count=len(legal_actions),
                decision_time_ms=(time.perf_counter() - start) * 1000.0,
                diagnostics={
                    "timeout_fallback": True,
                    "opponent": opponent_color(self.color).value,
                },
            )

        scored_actions.sort(key=lambda item: (item[0], item[1].short_label()))
        chosen_score, chosen_action = scored_actions[-1]
        return BotDecision(
            action=chosen_action,
            chosen_score=chosen_score,
            candidate_count=len(legal_actions),
            decision_time_ms=(time.perf_counter() - start) * 1000.0,
            diagnostics={
                "top_score": chosen_score,
                "evaluated_candidates": len(scored_actions),
                "opponent": opponent_color(self.color).value,
            },
        )


@dataclass
class HeuristicV2BotController:
    """Two-ply heuristic bot with root/reply pruning under a move-time budget."""

    color: Color
    agent_identity: AgentIdentity
    seed: Optional[int] = None
    max_move_time_ms: Optional[int] = None
    max_root_candidates: int = 12
    max_reply_candidates: int = 10

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)

    def choose_action(
        self,
        engine: QuantumChessEngine,
        legal_actions: list[BotAction],
        *,
        deadline_at_monotonic: Optional[float] = None,
    ) -> BotDecision:
        start = time.perf_counter()
        deadline = deadline_at_monotonic
        if deadline is None and self.max_move_time_ms is not None and self.max_move_time_ms > 0:
            deadline = start + (self.max_move_time_ms / 1000.0)

        ordered_actions = sorted(
            legal_actions,
            key=lambda action: (
                self._root_priority(engine, action),
                action.short_label(),
            ),
            reverse=True,
        )

        root_scored: list[tuple[float, BotAction]] = []
        for action in ordered_actions:
            if deadline is not None and time.perf_counter() >= deadline and root_scored:
                break
            score = self._score_my_action(engine, action)
            if score is None:
                continue
            root_scored.append((score, action))

        if not root_scored:
            chosen_action = legal_actions[0]
            return BotDecision(
                action=chosen_action,
                chosen_score=None,
                candidate_count=len(legal_actions),
                decision_time_ms=(time.perf_counter() - start) * 1000.0,
                diagnostics={
                    "timeout_fallback": True,
                    "depth": 2,
                    "opponent": opponent_color(self.color).value,
                },
            )

        root_scored.sort(key=lambda item: (-item[0], item[1].short_label()))
        root_candidates = [action for _, action in root_scored[: self.max_root_candidates]]

        opponent = opponent_color(self.color)
        best_action = root_candidates[0]
        best_score = float("-inf")
        alpha = float("-inf")
        total_replies_evaluated = 0
        alpha_prunes = 0
        deadline_hit = False

        for action in root_candidates:
            if deadline is not None and time.perf_counter() >= deadline and best_score > float("-inf"):
                deadline_hit = True
                break

            candidate_score, replies_evaluated, pruned = self._two_ply_score(
                engine,
                action,
                opponent,
                alpha,
                deadline,
            )
            total_replies_evaluated += replies_evaluated
            if pruned:
                alpha_prunes += 1

            if candidate_score > best_score:
                best_score = candidate_score
                best_action = action
                alpha = max(alpha, best_score)
            elif abs(candidate_score - best_score) <= 1e-9 and action.short_label() < best_action.short_label():
                best_action = action

        if best_score == float("-inf"):
            best_score = root_scored[0][0]
            best_action = root_scored[0][1]

        return BotDecision(
            action=best_action,
            chosen_score=best_score,
            candidate_count=len(legal_actions),
            decision_time_ms=(time.perf_counter() - start) * 1000.0,
            diagnostics={
                "depth": 2,
                "root_scored": len(root_scored),
                "root_considered": len(root_candidates),
                "replies_evaluated": total_replies_evaluated,
                "alpha_prunes": alpha_prunes,
                "reply_cap": self.max_reply_candidates,
                "deadline_hit": deadline_hit,
                "opponent": opponent.value,
            },
        )

    def _score_my_action(self, engine: QuantumChessEngine, action: BotAction) -> Optional[float]:
        eval_seed = self._rng.randrange(2**32)
        probe_engine = QuantumChessEngine(
            board=engine.board.copy(),
            sampler=RandomBernoulliSampler(seed=eval_seed),
        )
        outcome = apply_action(probe_engine, action)
        if not outcome.success:
            return None

        score = score_position(probe_engine, self.color)
        score += 8.0 * expected_capture_value(engine, action, self.color)
        if outcome.promoted_piece_id:
            score += 9.0
        score -= 0.5 * live_branch_count(probe_engine.board, self.color)
        return score

    def _two_ply_score(
        self,
        engine: QuantumChessEngine,
        action: BotAction,
        opponent: Color,
        alpha: float,
        deadline_at_monotonic: Optional[float],
    ) -> tuple[float, int, bool]:
        eval_seed = self._rng.randrange(2**32)
        root_engine = QuantumChessEngine(
            board=engine.board.copy(),
            sampler=RandomBernoulliSampler(seed=eval_seed),
        )
        root_outcome = apply_action(root_engine, action)
        if not root_outcome.success:
            return (-100000.0, 0, False)

        root_score = score_position(root_engine, self.color)
        root_score += 8.0 * expected_capture_value(engine, action, self.color)
        if root_outcome.promoted_piece_id:
            root_score += 9.0
        root_score -= 0.5 * live_branch_count(root_engine.board, self.color)

        if root_engine.board.winner is not None:
            return (root_score, 0, False)

        reply_actions = enumerate_legal_actions(
            root_engine,
            color=opponent,
            deadline_at_monotonic=deadline_at_monotonic,
            max_actions=max(1, self.max_reply_candidates * 2),
        )
        if not reply_actions:
            return (root_score, 0, False)

        reply_actions.sort(
            key=lambda reply: (
                self._reply_priority(root_engine, reply, opponent),
                reply.short_label(),
            ),
            reverse=True,
        )

        worst_reply_score = float("inf")
        replies_evaluated = 0
        alpha_pruned = False

        for reply in reply_actions:
            if replies_evaluated >= self.max_reply_candidates:
                break
            if deadline_at_monotonic is not None and time.perf_counter() >= deadline_at_monotonic and replies_evaluated > 0:
                break

            reply_seed = self._rng.randrange(2**32)
            reply_engine = QuantumChessEngine(
                board=root_engine.board.copy(),
                sampler=RandomBernoulliSampler(seed=reply_seed),
            )
            reply_outcome = apply_action(reply_engine, reply)
            if not reply_outcome.success:
                continue

            reply_score = score_position(reply_engine, self.color)
            reply_score -= 8.0 * expected_capture_value(root_engine, reply, opponent)
            if reply_outcome.promoted_piece_id:
                reply_score -= 9.0
            reply_score -= 0.5 * live_branch_count(reply_engine.board, self.color)

            worst_reply_score = min(worst_reply_score, reply_score)
            replies_evaluated += 1

            if worst_reply_score <= alpha:
                alpha_pruned = True
                break

        if worst_reply_score == float("inf"):
            return (root_score, replies_evaluated, alpha_pruned)

        return ((0.2 * root_score) + (0.8 * worst_reply_score), replies_evaluated, alpha_pruned)

    def _reply_priority(self, engine: QuantumChessEngine, action: BotAction, actor_color: Color) -> float:
        priority = expected_capture_value(engine, action, actor_color)
        if action.is_capture:
            priority += 0.8
        if action.action_kind == ActionKind.SPLIT:
            priority += 0.1
        elif action.action_kind == ActionKind.MERGE:
            priority += 0.05
        return priority

    def _root_priority(self, engine: QuantumChessEngine, action: BotAction) -> float:
        priority = expected_capture_value(engine, action, self.color)
        if action.is_capture:
            priority += 0.8

        piece = engine.board.get_piece(action.piece_id)
        if (
            piece is not None
            and piece.piece_type == PieceType.PAWN
            and action.action_kind == ActionKind.REGULAR
            and (
                (piece.color == Color.WHITE and action.target.row == 0)
                or (piece.color == Color.BLACK and action.target.row == 7)
            )
        ):
            priority += 12.0

        if action.action_kind == ActionKind.SPLIT:
            priority += 0.1
        elif action.action_kind == ActionKind.MERGE:
            priority += 0.05
        return priority


@dataclass
class _MCTSNode:
    """One tree node used by MCTS v1."""

    board_snapshot: object
    prior: float
    parent: Optional["_MCTSNode"] = None
    action_from_parent: Optional[BotAction] = None
    visits: int = 0
    value_sum: float = 0.0
    is_terminal: bool = False
    actions_initialized: bool = False
    candidate_actions: list[BotAction] = field(default_factory=list)
    action_priors: dict[BotAction, float] = field(default_factory=dict)
    children: dict[BotAction, "_MCTSNode"] = field(default_factory=dict)

    @property
    def mean_value(self) -> float:
        if self.visits == 0:
            return 0.0
        return self.value_sum / self.visits


@dataclass
class MCTSBotController:
    """MCTS v1 with progressive widening and stochastic rollouts."""

    color: Color
    agent_identity: AgentIdentity
    seed: Optional[int] = None
    max_move_time_ms: Optional[int] = None
    rollout_depth: int = 6
    rollout_max_actions: int = 12
    node_action_cap: int = 28
    exploration_weight: float = 1.25
    widening_c: float = 1.8
    widening_alpha: float = 0.5
    rollout_random_rate: float = 0.2
    default_move_time_ms: int = 220

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)

    def choose_action(
        self,
        engine: QuantumChessEngine,
        legal_actions: list[BotAction],
        *,
        deadline_at_monotonic: Optional[float] = None,
    ) -> BotDecision:
        start = time.perf_counter()
        deadline = deadline_at_monotonic
        if deadline is None:
            budget_ms = self.max_move_time_ms if self.max_move_time_ms and self.max_move_time_ms > 0 else self.default_move_time_ms
            deadline = start + (budget_ms / 1000.0)

        root = _MCTSNode(board_snapshot=engine.board.copy(), prior=1.0)
        self._initialize_node(
            root,
            legal_actions=legal_actions,
            deadline_at_monotonic=deadline,
        )

        if not root.candidate_actions:
            chosen_action = legal_actions[0]
            return BotDecision(
                action=chosen_action,
                chosen_score=None,
                candidate_count=len(legal_actions),
                decision_time_ms=(time.perf_counter() - start) * 1000.0,
                diagnostics={
                    "timeout_fallback": True,
                    "progressive_widening": True,
                    "simulations": 0,
                    "opponent": opponent_color(self.color).value,
                },
            )

        simulations = 0
        while time.perf_counter() < deadline:
            node = root
            path = [node]

            while True:
                if node.is_terminal:
                    break

                self._initialize_node(node, deadline_at_monotonic=deadline)
                if node.is_terminal:
                    break

                if self._can_expand(node):
                    action = self._next_unexpanded_action(node)
                    if action is None:
                        child = self._select_child(node)
                        if child is None:
                            break
                        node = child
                        path.append(node)
                        continue
                    child = self._expand_child(node, action, deadline_at_monotonic=deadline)
                    if child is None:
                        break
                    node = child
                    path.append(node)
                    break

                child = self._select_child(node)
                if child is None:
                    break
                node = child
                path.append(node)

            value = self._evaluate_node(node, deadline_at_monotonic=deadline)
            for visited in path:
                visited.visits += 1
                visited.value_sum += value
            simulations += 1

            if root.is_terminal:
                break

        if not root.children:
            chosen_action = root.candidate_actions[0]
            return BotDecision(
                action=chosen_action,
                chosen_score=None,
                candidate_count=len(legal_actions),
                decision_time_ms=(time.perf_counter() - start) * 1000.0,
                diagnostics={
                    "progressive_widening": True,
                    "simulations": simulations,
                    "root_actions_total": len(root.candidate_actions),
                    "root_children_expanded": 0,
                    "widening_c": self.widening_c,
                    "widening_alpha": self.widening_alpha,
                    "opponent": opponent_color(self.color).value,
                },
            )

        ranked_children = sorted(
            root.children.items(),
            key=lambda item: (
                item[1].visits,
                item[1].mean_value,
                item[0].short_label(),
            ),
        )
        chosen_action, chosen_node = ranked_children[-1]
        return BotDecision(
            action=chosen_action,
            chosen_score=chosen_node.mean_value,
            candidate_count=len(legal_actions),
            decision_time_ms=(time.perf_counter() - start) * 1000.0,
            diagnostics={
                "progressive_widening": True,
                "simulations": simulations,
                "root_actions_total": len(root.candidate_actions),
                "root_children_expanded": len(root.children),
                "selected_visits": chosen_node.visits,
                "rollout_depth": self.rollout_depth,
                "widening_c": self.widening_c,
                "widening_alpha": self.widening_alpha,
                "opponent": opponent_color(self.color).value,
            },
        )

    def _initialize_node(
        self,
        node: _MCTSNode,
        *,
        legal_actions: Optional[list[BotAction]] = None,
        deadline_at_monotonic: Optional[float] = None,
    ) -> None:
        if node.actions_initialized:
            return
        if getattr(node.board_snapshot, "winner", None) is not None:
            node.is_terminal = True
            node.actions_initialized = True
            return

        probe_engine = QuantumChessEngine(
            board=node.board_snapshot.copy(),
            sampler=RandomBernoulliSampler(seed=self._rng.randrange(2**32)),
        )
        actor_color = probe_engine.board.turn
        if legal_actions is None:
            try:
                legal_actions = enumerate_legal_actions(
                    probe_engine,
                    deadline_at_monotonic=deadline_at_monotonic,
                    max_actions=self.node_action_cap,
                )
            except Exception:
                node.is_terminal = True
                node.actions_initialized = True
                return
        if not legal_actions:
            node.is_terminal = True
            node.actions_initialized = True
            return

        scored_actions = [
            (self._policy_priority(probe_engine, action, actor_color), action)
            for action in legal_actions
        ]
        scored_actions.sort(key=lambda item: (item[0], item[1].short_label()), reverse=True)
        node.candidate_actions = [action for _, action in scored_actions]

        total_prior = sum(max(0.001, score) for score, _ in scored_actions)
        if total_prior <= 0:
            total_prior = float(len(scored_actions))
        node.action_priors = {
            action: (max(0.001, score) / total_prior)
            for score, action in scored_actions
        }
        node.actions_initialized = True

    def _policy_priority(self, engine: QuantumChessEngine, action: BotAction, actor_color: Color) -> float:
        priority = 1.0
        priority += 1.5 * expected_capture_value(engine, action, actor_color)
        if action.is_capture:
            priority += 0.75

        piece = engine.board.get_piece(action.piece_id)
        if (
            piece is not None
            and piece.piece_type == PieceType.PAWN
            and action.action_kind == ActionKind.REGULAR
            and (
                (piece.color == Color.WHITE and action.target.row == 0)
                or (piece.color == Color.BLACK and action.target.row == 7)
            )
        ):
            priority += 8.0

        if action.action_kind == ActionKind.SPLIT:
            priority += 0.12
        elif action.action_kind == ActionKind.MERGE:
            priority += 0.08
        return priority

    def _progressive_widening_limit(self, node: _MCTSNode) -> int:
        total_actions = len(node.candidate_actions)
        if total_actions == 0:
            return 0
        return min(
            total_actions,
            max(1, int(self.widening_c * ((node.visits + 1) ** self.widening_alpha))),
        )

    def _can_expand(self, node: _MCTSNode) -> bool:
        if not node.candidate_actions:
            return False
        if len(node.children) >= len(node.candidate_actions):
            return False
        return len(node.children) < self._progressive_widening_limit(node)

    def _next_unexpanded_action(self, node: _MCTSNode) -> Optional[BotAction]:
        for action in node.candidate_actions:
            if action not in node.children:
                return action
        return None

    def _expand_child(
        self,
        node: _MCTSNode,
        action: BotAction,
        *,
        deadline_at_monotonic: Optional[float] = None,
    ) -> Optional[_MCTSNode]:
        if deadline_at_monotonic is not None and time.perf_counter() >= deadline_at_monotonic:
            return None

        probe_engine = QuantumChessEngine(
            board=node.board_snapshot.copy(),
            sampler=RandomBernoulliSampler(seed=self._rng.randrange(2**32)),
        )
        try:
            outcome = apply_action(probe_engine, action)
        except Exception:
            child = _MCTSNode(
                board_snapshot=node.board_snapshot.copy(),
                prior=node.action_priors.get(action, 0.01),
                parent=node,
                action_from_parent=action,
                visits=1,
                value_sum=-100000.0,
                is_terminal=True,
                actions_initialized=True,
            )
            node.children[action] = child
            return child
        prior = node.action_priors.get(action, 0.01)

        if not outcome.success:
            child = _MCTSNode(
                board_snapshot=node.board_snapshot.copy(),
                prior=prior,
                parent=node,
                action_from_parent=action,
                visits=1,
                value_sum=-100000.0,
                is_terminal=True,
                actions_initialized=True,
            )
            node.children[action] = child
            return child

        child = _MCTSNode(
            board_snapshot=probe_engine.board.copy(),
            prior=prior,
            parent=node,
            action_from_parent=action,
        )
        node.children[action] = child
        return child

    def _select_child(self, node: _MCTSNode) -> Optional[_MCTSNode]:
        if not node.children:
            return None

        parent_scale = (node.visits + 1) ** 0.5
        best_action: Optional[BotAction] = None
        best_score = float("-inf")

        for action in node.candidate_actions:
            child = node.children.get(action)
            if child is None:
                continue
            prior = node.action_priors.get(action, child.prior if child.prior > 0 else 0.01)
            q_value = child.mean_value
            u_value = self.exploration_weight * prior * parent_scale / (1.0 + child.visits)
            puct_score = q_value + u_value

            if puct_score > best_score:
                best_score = puct_score
                best_action = action
            elif (
                abs(puct_score - best_score) <= 1e-9
                and best_action is not None
                and action.short_label() < best_action.short_label()
            ):
                best_action = action

        if best_action is None:
            return None
        return node.children.get(best_action)

    def _evaluate_node(
        self,
        node: _MCTSNode,
        *,
        deadline_at_monotonic: Optional[float] = None,
    ) -> float:
        probe_engine = QuantumChessEngine(
            board=node.board_snapshot.copy(),
            sampler=RandomBernoulliSampler(seed=self._rng.randrange(2**32)),
        )

        if probe_engine.board.winner is not None:
            return score_position(probe_engine, self.color)

        for _ in range(self.rollout_depth):
            if deadline_at_monotonic is not None and time.perf_counter() >= deadline_at_monotonic:
                break
            if probe_engine.board.winner is not None:
                break

            actor_color = probe_engine.board.turn
            try:
                rollout_actions = enumerate_legal_actions(
                    probe_engine,
                    deadline_at_monotonic=deadline_at_monotonic,
                    max_actions=self.rollout_max_actions,
                )
            except Exception:
                break
            if not rollout_actions:
                break

            rollout_actions.sort(
                key=lambda action: (
                    self._policy_priority(probe_engine, action, actor_color),
                    action.short_label(),
                ),
                reverse=True,
            )

            if len(rollout_actions) > 1 and self._rng.random() < self.rollout_random_rate:
                pool = rollout_actions[: min(4, len(rollout_actions))]
                rollout_action = pool[self._rng.randrange(len(pool))]
            else:
                rollout_action = rollout_actions[0]

            try:
                outcome = apply_action(probe_engine, rollout_action)
            except Exception:
                break
            if not outcome.success:
                break

        return score_position(probe_engine, self.color)

    def _root_priority(self, engine: QuantumChessEngine, action: BotAction) -> float:
        priority = expected_capture_value(engine, action, self.color)
        if action.is_capture:
            priority += 0.8

        piece = engine.board.get_piece(action.piece_id)
        if (
            piece is not None
            and piece.piece_type == PieceType.PAWN
            and action.action_kind == ActionKind.REGULAR
            and (
                (piece.color == Color.WHITE and action.target.row == 0)
                or (piece.color == Color.BLACK and action.target.row == 7)
            )
        ):
            priority += 12.0

        if action.action_kind == ActionKind.SPLIT:
            priority += 0.1
        elif action.action_kind == ActionKind.MERGE:
            priority += 0.05
        return priority


CONTROLLER_CATALOG: dict[str, ControllerDefinition] = {
    "human": ControllerDefinition(key="human", label="Human", kind="human"),
    "random_v1": ControllerDefinition(
        key="random_v1",
        label="Random Bot",
        kind="bot",
        strategy_name="random_v1",
        version="v1",
    ),
    "heuristic_v1": ControllerDefinition(
        key="heuristic_v1",
        label="Heuristic Bot",
        kind="bot",
        strategy_name="heuristic_v1",
        version="v1",
    ),
    "heuristic_v2": ControllerDefinition(
        key="heuristic_v2",
        label="Heuristic Bot v2",
        kind="bot",
        strategy_name="heuristic_v2",
        version="v2",
    ),
    "mcts_v1": ControllerDefinition(
        key="mcts_v1",
        label="MCTS Bot",
        kind="bot",
        strategy_name="mcts_v1",
        version="v1",
    ),
}

CONTROLLER_ORDER = ["human", "random_v1", "heuristic_v1", "heuristic_v2", "mcts_v1"]
BOT_CATALOG = {
    key: definition
    for key, definition in CONTROLLER_CATALOG.items()
    if definition.kind == "bot"
}


def build_controller(
    key: str,
    color: Color,
    *,
    seed: Optional[int] = None,
    move_time_limit_ms: Optional[int] = None,
    human_name: Optional[str] = None,
) -> Controller:
    """Instantiate a controller from the shared catalog."""
    definition = CONTROLLER_CATALOG[key]
    if definition.kind == "human":
        return HumanController(
            color=color,
            agent_identity=AgentIdentity(
                name=human_name or ("Player 1" if color == Color.WHITE else "Player 2"),
                kind="human",
            ),
        )

    agent_identity = AgentIdentity(
        name=definition.label,
        kind="bot",
        strategy_name=definition.strategy_name,
        version=definition.version,
        config_json={
            "seeded": seed is not None,
            "move_time_limit_ms": move_time_limit_ms,
        },
    )
    if key == "random_v1":
        return RandomBotController(
            color=color,
            agent_identity=agent_identity,
            seed=seed,
            max_move_time_ms=move_time_limit_ms,
        )
    if key == "heuristic_v1":
        return HeuristicBotController(
            color=color,
            agent_identity=agent_identity,
            seed=seed,
            max_move_time_ms=move_time_limit_ms,
        )
    if key == "heuristic_v2":
        return HeuristicV2BotController(
            color=color,
            agent_identity=agent_identity,
            seed=seed,
            max_move_time_ms=move_time_limit_ms,
        )
    if key == "mcts_v1":
        return MCTSBotController(
            color=color,
            agent_identity=agent_identity,
            seed=seed,
            max_move_time_ms=move_time_limit_ms,
        )
    raise KeyError(f"Unknown controller key: {key}")


def controller_label(key: str) -> str:
    """Return the user-facing label for one controller key."""
    return CONTROLLER_CATALOG[key].label


def automated_controller_keys() -> list[str]:
    """Return controller keys that can drive fully automated matches."""
    return list(BOT_CATALOG.keys())

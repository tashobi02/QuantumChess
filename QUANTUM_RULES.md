# Quantum Chess Rules

> *A Stochastic Simulation of Probabilistic States*

---

## Table of Contents

1. [Overview](#overview)
2. [Formal Definitions](#formal-definitions)
3. [Piece States and Constraints](#piece-states-and-constraints)
4. [Move Types](#move-types)
   - [Classical Move](#classical-move)
   - [Split Move](#split-move)
   - [Merge Move](#merge-move)
5. [Capture Procedure](#capture-procedure)
   - [Step 1 — Observe the Attacker](#step-1--observe-the-attacker)
   - [Step 2 — Observe the Path](#step-2--observe-the-path)
   - [Step 3 — Observe the Defender](#step-3--observe-the-defender)
   - [Collapse Rule](#collapse-rule)
   - [Pawn Captures](#pawn-captures)
6. [Passing Through Superposed Pieces](#passing-through-superposed-pieces)
   - [Single Blocker](#single-blocker)
   - [Multiple Blockers](#multiple-blockers)
   - [Global Normalisation](#global-normalisation)
7. [Entanglement](#entanglement)
8. [Special Piece Rules](#special-piece-rules)
   - [Kings](#kings)
   - [Pawns](#pawns)
   - [Castling](#castling)
   - [En Passant](#en-passant)
   - [Pawn Promotion](#pawn-promotion)

---

## Overview

Quantum Chess is a variant of classical chess that introduces **randomness and state uncertainty** inspired by quantum mechanics. Its key characteristics are:

- Pieces exist in **probabilistic states** — a piece may simultaneously occupy multiple squares, each with an associated probability.
- **Multiple possible board states** co-exist at any given time.
- The game can only be played on a computer; a physical board cannot represent superposed positions.

Quantum Chess has never been a widely adopted variant, partly because its rules have differed across implementations and have never been fully documented. This document provides both plain-language rules and their formal mathematical definitions, and reflects the current `backend.quantum` implementation.

---

## Formal Definitions

Let $\mathcal{B}$ be the set of all 64 board squares. A **piece** is any one of the 32 starting chessmen, uniquely identified by colour, type, and origin. Each piece $X$ is associated with a **state distribution**:

$$\mathcal{S}(X) = \{(s_i,\ p_i) \mid s_i \in \mathcal{B},\ p_i \in (0,\ 1]\}$$

Each pair $(s_i, p_i)$ is called a **branch** of $X$, interpreted as "$X$ occupies square $s_i$ with probability $p_i$."

The marginal probability of piece $X$ being at square $s$ is:

$$P(X \in s) = \begin{cases} p_i & \text{if } (s,\ p_i) \in \mathcal{S}(X) \\ 0 & \text{otherwise} \end{cases}$$

The **existence probability** of $X$ is:

$$P(X\ \text{exists}) = \sum_{(s_i,\ p_i)\,\in\,\mathcal{S}(X)} p_i$$

Two pieces $X$ and $Y$ are **entangled** when their probability distributions are not independent — an observation on one alters the state of the other. In this implementation, this is represented by a set of conditional entanglement rules $\mathcal{E}$, detailed in [Entanglement](#entanglement).

> **Notation note.** Throughout this document, $X$ and $Y$ denote arbitrary pieces; $\alpha$ and $\beta$ denote pieces in the context of passing-through moves; $s, t, o, d$ denote squares; $p, q$ denote probability values.

---

## Piece States and Constraints

### Conservation of Probability

Unlike a standard probability distribution, piece probabilities do **not** normalise to 1 across all pieces — they normalise to 1 **per piece**. The total percentage of all branches of the same piece must always sum to exactly 100%:

$$\sum_{(s_i,\ p_i)\,\in\,\mathcal{S}(X)} p_i = 1 \qquad \forall\ X$$

This invariant must hold at all times. Any operation that removes a branch triggers **global normalisation** of the remaining branches (see [Global Normalisation](#global-normalisation)).

### Initial State

All pieces begin the game in **classical state** — a single branch at full probability:

$$\mathcal{S}(X) = \{(s_0,\ 1)\} \qquad \forall\ X$$

where $s_0$ is the piece's standard starting square.

### Minimum Branch Probability

To prevent indefinitely small fragments, every branch must maintain a minimum probability:

$$p_i \geq p_{\min} = \frac{1}{8} = 12.5\%$$

Any operation that would produce a branch with $p_i < p_{\min}$ is **illegal**. This means a piece can be split at most three times from its starting state:

$$1 \xrightarrow{\text{split}} \frac{1}{2},\frac{1}{2} \xrightarrow{\text{split one copy}} \frac{1}{4},\frac{1}{4},\frac{1}{2} \xrightarrow{\text{split again}} \frac{1}{8},\frac{1}{8},\frac{1}{4},\frac{1}{2}$$

At $\frac{1}{8}$, a branch has reached the minimum and **cannot be split further**.

---

## Move Types

On each turn, the active player performs exactly one of the following move types.

### Classical Move

A classical move relocates one branch of a piece to a new square, following standard chess movement rules. Given branch $(s, p) \in \mathcal{S}(X)$ moving to empty square $t$:

$$\mathcal{S}'(X) = \bigl(\mathcal{S}(X) \setminus \{(s,\ p)\}\bigr) \cup \{(t,\ p)\}$$

The branch probability $p$ is **unchanged**. All other branches of $X$ are unaffected. The conservation constraint is trivially preserved.

> **How to perform:** Select "Regular" mode, click the piece, then click a highlighted destination square.

---

### Split Move

A split move sends one branch of a piece in two legal directions simultaneously, creating two new branches each with half the original branch's probability.

Given branch $(s, p) \in \mathcal{S}(X)$ splitting to legal empty squares $t_1$ and $t_2$:

$$\mathcal{S}'(X) = \bigl(\mathcal{S}(X) \setminus \{(s,\ p)\}\bigr) \cup \left\{\Bigl(t_1,\ \tfrac{p}{2}\Bigr),\ \Bigl(t_2,\ \tfrac{p}{2}\Bigr)\right\}$$

**Legality constraint — minimum probability:**

$$\frac{p}{2} \geq \frac{1}{8} \implies p \geq \frac{1}{4}$$

A branch may only be split if its probability is at least 25%. A branch at exactly 12.5% **cannot be split**.

**Conservation check:**

$$\sum \mathcal{S}'(X) = \sum \mathcal{S}(X) - p + \frac{p}{2} + \frac{p}{2} = \sum \mathcal{S}(X) \checkmark$$

Additional rules:

- **Neither destination may be a capture** — both $t_1$ and $t_2$ must be empty.
- The two resulting branches are **entangled** with each other by definition — they belong to the same piece, so an observation confirming one location eliminates the other.

> **How to perform:** Select "Split" mode, click the piece, then click two distinct highlighted destination squares.

---

### Merge Move

A merge move recombines two branches of the **same original piece** that both have a legal move to a shared empty destination square $t$.

Given branches $(s_1, p_1)$ and $(s_2, p_2)$ of piece $X$, both legally able to reach empty square $t$:

$$\mathcal{S}'(X) = \bigl(\mathcal{S}(X) \setminus \{(s_1,\ p_1),\,(s_2,\ p_2)\}\bigr) \cup \{(t,\ p_1 + p_2)\}$$

**Conservation check:**

$$\sum \mathcal{S}'(X) = \sum \mathcal{S}(X) - p_1 - p_2 + (p_1 + p_2) = \sum \mathcal{S}(X) \checkmark$$

**Implicit merge via classical move.** If a branch $(s_1, p_1)$ moves classically to square $s_2$ where another branch $(s_2, p_2)$ of the same piece already resides, an implicit merge occurs automatically:

$$\mathcal{S}'(X) = \bigl(\mathcal{S}(X) \setminus \{(s_1,\ p_1),\,(s_2,\ p_2)\}\bigr) \cup \{(s_2,\ p_1 + p_2)\}$$

**Restrictions:**

- Only branches of the **same original piece** may merge. Two different knights of the same colour, for example, are distinct pieces and cannot merge.
- The target square must be **empty** (or occupied by the merging piece's own branch — see implicit merge above). Merging is never a capturing move.

> **How to perform:** Select "Merge" mode. All pieces with at least two branches sharing a reachable common square will be highlighted. Select two branches, then select the shared destination.

---

## Capture Procedure

Captures follow a **sequential three-step observation process**. Each step may terminate the procedure early. Importantly, **every piece observed during this process collapses to a single branch** — this is the collapse rule, detailed below.

For a capture attempt where attacker $A$ at branch $(s, p_A)$ attempts to capture defender $D$ at branch $(t, p_D)$:

### Step 1 — Observe the Attacker

Sample an observation for the attacker:

$$O_A \sim \text{Bernoulli}(p_A), \quad P(O_A = 1) = p_A, \quad P(O_A = 0) = 1 - p_A$$

- **If $O_A = 0$:** The attacker is not at $s$. The branch $(s, p_A)$ is removed, global normalisation applies to $A$. The capture **fails**. Turn ends.
- **If $O_A = 1$:** The attacker is confirmed at $s$. Proceed to Step 2.

### Step 2 — Observe the Path

This step applies only to **sliding pieces** (rooks, bishops, queens) whose path from $s$ to $t$ passes through intermediate squares. For each intermediate square $m_k$ occupied by any piece $B_k$ with $P(B_k \in m_k) = q_k > 0$:

$$O_{B_k} \sim \text{Bernoulli}(q_k)$$

- **If any $O_{B_k} = 1$:** A blocking piece is confirmed on the path. The path is **obstructed**. The capture **fails**. Turn ends. All observed pieces still collapse (see Collapse Rule).
- **If all $O_{B_k} = 0$:** The path is clear. Proceed to Step 3.

For knights and pawns, there are no intermediate squares — Step 2 is skipped.

### Step 3 — Observe the Defender

Sample an observation for the defender:

$$O_D \sim \text{Bernoulli}(p_D), \quad P(O_D = 1) = p_D, \quad P(O_D = 0) = 1 - p_D$$

- **If $O_D = 0$:** The defender is not at the observed defender square.  
  - For **non-pawns**, the attacker moves to $t$.  
  - For **pawns**, diagonal movement into an empty square is illegal, so the attacker remains at source after its Step-1 collapse.  
  In both cases, the observed defender branch is removed and global normalisation applies to $D$.
- **If $O_D = 1$:** The defender is confirmed at the observed defender square. The **capture succeeds** — that defender branch is removed, and $A$ moves to $t$.

### Collapse Rule

Every piece whose observation is sampled during a capture procedure **collapses to a single branch**. For a piece $X$ observed at square $s$:

$$O_X = 1 \implies \mathcal{S}'(X) = \{(s,\ 1)\}$$

$$O_X = 0 \implies \mathcal{S}'(X) = \mathcal{S}(X) \setminus \{(s,\ p_s)\} \quad \text{then global normalisation}$$

This applies to the attacker, all path pieces, and the defender — regardless of whether the capture ultimately succeeds.

**Overall probability of a successful capture** (sliding piece, single intermediate blocker $B$):

$$P(\text{capture}) = p_A \cdot (1 - q_B) \cdot p_D$$

For a non-sliding piece (no path blockers):

$$P(\text{capture}) = p_A \cdot p_D$$

---

### Pawn Captures

Pawn captures are a special case of Step 3. Because a pawn's diagonal move is **only legal if it captures** — it may not move diagonally to an empty square — the defender must be present for a successful capture. If $O_D = 0$, the pawn does **not** advance and remains at its source square after collapse.

Full pawn capture outcomes for pawn $A$ at $(s, p_A)$ capturing target $D$ at $(t, p_D)$:

| $O_A$ | $O_D$ | Outcome |
|:---:|:---:|---|
| 0 | — | Pawn branch at $s$ removed; $D$ unchanged. |
| 1 | 0 | Pawn collapses to $s$ at 100% and stays at $s$; $D$ branch at observed defender square is removed and $D$ normalised. |
| 1 | 1 | Capture succeeds: pawn collapses to $s$, moves to $t$; $D$ branch at $t$ removed and $D$ normalised. |

$$P(\text{pawn capture succeeds}) = p_A \cdot p_D$$

---

## Passing Through Superposed Pieces

When a piece moves along a path that passes through a square occupied by a piece in superposition, the moving piece **cannot simply pass through** — it must split based on whether the blocking piece is present.

### Single Blocker

Let piece $\alpha$ at branch $(o, p_\alpha)$ attempt to move to destination $d$, passing through square $m$ where piece $\beta$ has $P(\beta \in m) = q$.

The move is only possible if $\beta$ is *not* at $m$. The branch $(o, p_\alpha)$ splits:

$$\mathcal{S}'(\alpha) = \bigl(\mathcal{S}(\alpha) \setminus \{(o,\ p_\alpha)\}\bigr) \cup \{(d,\ p_\alpha^{\,\text{pass}}),\ (o,\ p_\alpha^{\,\text{block}})\}$$

where the two resulting branches have probabilities:

$$p_\alpha^{\,\text{pass}} = p_\alpha \cdot (1 - q) \qquad \text{(passed through — } \beta \text{ was not blocking)}$$

$$p_\alpha^{\,\text{block}} = p_\alpha \cdot q \qquad \text{(stayed — } \beta \text{ was blocking)}$$

**Conservation check:**

$$p_\alpha^{\,\text{pass}} + p_\alpha^{\,\text{block}} = p_\alpha(1-q) + p_\alpha q = p_\alpha \checkmark$$

**Minimum probability constraint:** Both resulting branches must satisfy $p \geq \frac{1}{8}$:

$$p_\alpha(1 - q) \geq \frac{1}{8} \quad \text{and} \quad p_\alpha \cdot q \geq \frac{1}{8}$$

If either branch would fall below $p_{\min}$, the pass-through move is **illegal**.

### Multiple Blockers

If $\alpha$ must pass through intermediate squares $M = \{m_1, m_2, \ldots, m_n\}$ occupied by a set of distinct blocking pieces $B$, branches of the **same** piece are mutually exclusive rather than independent, so piece $\beta \in B$ leaves the path clear with probability $\max\!\left(0,\ 1 - \sum_{m \in M} P(\beta \in m)\right)$. Multiplying over distinct blocking pieces gives:

$$p_\alpha^{\,\text{pass}} = p_\alpha \cdot \prod_{\beta \in B} \max\!\left(0,\ 1 - \sum_{m \in M} P(\beta \in m)\right)$$

For example, if one piece occupies two path squares with probabilities $0.5$ and $0.5$, its clear probability is $1 - (0.5 + 0.5) = 0$ and the move is illegal; if it occupies two path squares with $0.25$ and $0.25$ (and $0.5$ off the path), its clear probability is $1 - (0.25 + 0.25) = 0.5$. When every occupied square on the path belongs to a distinct piece $\beta_k$ with probability $q_k$, this reduces to $p_\alpha \cdot \prod_{k=1}^{n} (1 - q_k)$.

In the current engine, all non-passing mass is aggregated back to the **source** branch (not split into per-blocker intermediate branches):

$$p_\alpha^{\,\text{blocked,source}} = p_\alpha - p_\alpha^{\,\text{pass}}$$

So the resulting state is:

$$\mathcal{S}'(\alpha)=\bigl(\mathcal{S}(\alpha)\setminus\{(o,p_\alpha)\}\bigr)\cup\{(d,p_\alpha^{\,\text{pass}}),(o,p_\alpha^{\,\text{blocked,source}})\}$$

Conservation still holds:

$$p_\alpha^{\,\text{pass}} + p_\alpha^{\,\text{blocked,source}} = p_\alpha \checkmark$$

Both resulting branches must satisfy the minimum branch threshold; otherwise, the move is illegal.

**No normalisation occurs** from pass-through splits alone. The probability is distributed across branches. Normalisation only occurs when a branch is **removed** by an observation.

---

### Global Normalisation

Whenever a branch is **removed** — due to a failed observation, a blocked capture, or measurement — the remaining branches of that piece are rescaled so that $\sum p_i = 1$ is restored.

Let $\mathcal{S}(X) = \{(s_j, p_j)\}$ and suppose branch $(s_r, p_r)$ is removed. The new probabilities of all remaining branches are:

$$p'_j = \frac{p_j}{1 - p_r} \qquad \forall\ j \neq r$$

**Verification:**

$$\sum_{j \neq r} p'_j = \frac{1}{1 - p_r} \sum_{j \neq r} p_j = \frac{1 - p_r}{1 - p_r} = 1 \checkmark$$

**Two-branch special case.** If $\mathcal{S}(X) = \{(s, p),\ (s', 1-p)\}$ and the branch at $s$ is removed:

$$p'_{s'} = \frac{1 - p}{1 - p} = 1 \implies \mathcal{S}'(X) = \{(s',\ 1)\}$$

The piece collapses to a classical single-location state at $s'$.

**Triggers for global normalisation:**

- Attacker branch fails ($O_A = 0$) → normalise attacker
- Path blocker branch fails ($O_{B_k} = 0$) → normalise blocker $B_k$
- Defender branch removed by capture → normalise defender
- Any branch reduced below $p_{\min}$ — the operation causing it is illegal and should not be permitted

---

## Entanglement

The branching created by pass-through moves introduces **entanglement** — a correlation between branches of $\alpha$ and the state of the blocking piece $\beta$.

After a **single-blocker** pass-through over square $m$ with blocker probability $q$, the two resulting branches of $\alpha$ are conditionally exclusive:

$$O_\beta = 1\ (\beta \text{ is at } m) \implies \text{remove pass branch at destination}$$

$$O_\beta = 0\ (\beta \text{ is not at } m) \implies \text{remove blocked branch at source}$$

When a pass-through or **split move** is blocked by **different pieces**, the engine registers only present-state dependencies for each blocked square (except for the per-path off-path-absent rule below if one of those pieces blocks two or more squares of the same path):

$$O_{\beta_k}=1 \implies \text{remove pass branch at destination}$$

while $O_{\beta_k}=0$ does not remove the source branch because another blocking piece may still have contributed blocked mass there. When only one split path is blocked by a single blocker on one square, or both split paths cross the same blocker on the same square, both present- and absent-state dependencies are registered.

When a **single piece blocks two or more squares**, the engine registers $O_\beta=1$ at each blocked square to remove that path's pass branch (and does not register on-path $O_\beta=0$ to remove the source branch), plus two off-path rules:

- **Off-path absent removes the pass branch:** when a piece blocks two or more squares of that same path and has exactly one branch off that path, observing that off-path branch absent ($O_\beta=0$) removes that path's pass branch.
- **Off-path present removes the source branch:** when one piece accounts for every blocker of the move and blocks two or more squares (on one path or over both split paths), observing any branch of that piece outside those blocked squares present ($O_\beta=1$) removes the source branch.

Whenever one of these removals occurs, global normalisation of the affected piece follows.

**Tracking moved branches.** Links store piece IDs and squares. When a linked branch (trigger or affected) relocates intact to an empty square (classical move, castling, capture relocation, or pawn promotion), its links follow it to the new square (and new promoted ID). When a linked branch splits, divides via pass-through, or merges onto a square where the same piece already has a branch, links referencing that branch are dropped so stale rules cannot remove unrelated mass.

**Split-castling entanglement.** Split castling registers two-way links between the king and the castling rook(s) so that observing any of them settles the partner(s) into matching positions:

$$\text{king} \in t_{\text{castle}} \iff \text{rook} \in r_{\text{castle}}, \qquad \text{king} \in t_{\text{other}} \iff \text{rook} \in r_{\text{source}}$$

In dual split-castling (queen-side + king-side), both rooks are linked both to the king and to each other so that one side castling settles the opposite rook at its starting square.

**Model limits (one-way conditional links).** Pass-through links are one-way conditional branch-removal rules with per-piece renormalisation rather than a full joint whole-board state table:

- **One-way updates:** observing the moving piece of a pass-through does not update the blocker's probability distribution (unlike split castling, which registers symmetric king–rook links).
- **Exact probabilities:** when the pieces are not yet linked by an earlier move, observing a blocker reproduces exact joint conditional probabilities for a whole piece over a single blocker on one square (a move that is not a split, or a split whose two paths both cross that same square, when that square is observed or the blocker collapses), and for a whole piece in a move that is not a split, with one blocker on multiple squares of its path when observed present on the path, or present or absent at its single off-path square (or present at any off-path square). Split castling reproduces exact joint probabilities when observing either the king or the rook(s) while their links are intact.
- **Approximate weights:** when multiple blockers share a source branch, a blocker is observed absent on one of several blocked squares of a path, or the moving piece holds other unrelated branches, renormalised weights can differ from exact joint odds. For example, after a split over two independent 50% blockers, observing one absent leaves the source at $\frac{1}{2}$ and each destination at $\frac{1}{4}$ instead of exact odds $\frac{1}{2}, \frac{1}{4}, \frac{1}{4}$ (clear destination, other destination, source); and for one blocker at `a2` ($\frac{1}{4}$), `a3` ($\frac{1}{4}$), `h8` ($\frac{1}{2}$), observing `a2` absent leaves the mover at $\frac{1}{2}/\frac{1}{2}$ instead of $\frac{2}{3}/\frac{1}{3}$.
- **Possible squares:** links never rule out a square that is still possible. When the pieces involved are not yet linked by an earlier move, one blocker observation right after the move also preserves the exact set of possible squares. Pieces that an earlier move already linked are still treated as independent, so an impossible square can appear or stay. The same can happen after several observations (for example, two blockers on one path both observed absent, leaving the source branch present), or after a split or merge drops links.

**Entanglement chains.** Pieces can be entangled with multiple other pieces simultaneously. Observing one piece anywhere in the chain can cascade through all entangled pieces, causing large-scale board-state changes in a single step.

**Self-entanglement.** All branches of the same piece are always entangled with one another — confirming a piece at branch $s_i$ removes all other branches $(s_j, p_j)$ for $j \neq i$ and sets $p_i = 1$.

---

## Special Piece Rules

### Kings

Kings obey all general rules with the following specific constraints:

**Splitting.** Kings may split, but each resulting branch must meet a higher minimum:

$$\frac{p}{2} \geq \frac{1}{4} = 25\% \implies p \geq \frac{1}{2}$$

A king branch may only be split if its probability is at least 50%. In practice, this allows at most one additional split from a 50% branch (e.g., $0.5 \to 0.25 + 0.25$), so a king can temporarily have three branches such as $0.5, 0.25, 0.25$.

**Merging.** Kings may perform merge moves when the same merge legality rules are satisfied (both selected king branches must legally reach the merge target and all required paths must be clear).

**Win condition.** The game ends when all branches of a player's king are eliminated:

$$P(\text{king exists}) = \sum_{(s_i,\ p_i)\,\in\,\mathcal{S}(\text{king})} p_i = 0$$

As long as $P(\text{king exists}) > 0$ the game continues. There is no concept of check or checkmate; a player loses only when their king's existence probability reaches exactly zero.

> *Strategic note: Splitting the king makes its location uncertain, not its existence. When an observation removes one branch, the others are renormalised, so $P(\text{king exists})$ is always exactly 1 or 0. It drops to 0 only when the king itself is captured, and the game ends immediately. A king split never creates a branch below 25%.*

---

### Pawns

Pawns obey standard chess movement rules with the following additions:

**Forward movement.** A pawn may not move forward (non-capture) into a square that is occupied by any branch of any piece with $p > 0$. Unlike other pieces, pawns cannot pass through or move to a probabilistically occupied square — the forward square must be completely empty.

**Captures.** Pawn diagonal captures follow the dual-observation rule described in [Pawn Captures](#pawn-captures). A pawn may only move diagonally if it captures; an empty diagonal target square makes the diagonal move illegal.

---

### Castling

Castling follows classical chess movement geometry with quantum constraints:

- There is no check/checkmate restriction on castling legality.
- Classical castling requires unmoved king and rook, clear path, empty king and rook destinations, and fully classical source branches for king and rook ($p=1$ at their source squares).
- Castling can appear inside a king split, but the current implementation only supports split-castling from a fully classical king source branch ($p=1$), with involved rook source branch(es) also classical ($p=1$).

If castling is one branch of a split from king source probability $p$:

$$\mathcal{S}'(\text{king})=\left\{\left(t_{\text{castle}},\frac{p}{2}\right),\left(t_{\text{other}},\frac{p}{2}\right)\right\}$$

$$\mathcal{S}'(\text{rook})=\left\{\left(r_{\text{source}},\frac{p}{2}\right),\left(r_{\text{castle}},\frac{p}{2}\right)\right\}$$

Implementation constraints for split-castling:

- The non-castling king destination must be a legal one-step king move.
- The non-castling destination cannot overlap the rook castling destination.
- For one-sided split-castling, the second king branch cannot continue along the same castling line toward the rook.
- Dual split-castling is allowed only on opposite sides (queen-side + king-side) and requires two distinct rooks.
- The king and involved rook(s) are linked via two-way entanglement rules (see [Entanglement](#entanglement)), so observing either piece settles the matching castled or uncastled state.

---

### En Passant

En passant is legal and follows classical chess rules. Only a classical two-square pawn advance enables en passant; a pawn split (such as splitting from `e2` to `e3` and `e4`) does not create an en passant square because it leaves a real branch on `e3` that can be captured directly, making en passant there ambiguous. The dual-observation procedure from [Pawn Captures](#pawn-captures) applies identically.

Let $p_A = P(\text{capturing pawn} \in s_A)$ and $p_D = P(\text{target pawn} \in s_D)$ (the defender pawn's capture square tracked by en-passant metadata). Observations proceed:

$$O_A \sim \text{Bernoulli}(p_A), \qquad O_D \sim \text{Bernoulli}(p_D) \text{ (only if } O_A = 1\text{)}$$

$$P(\text{en passant succeeds}) = p_A \cdot p_D$$

| $O_A$ | $O_D$ | Result |
|:---:|:---:|---|
| 0 | — | Attacker branch removed and normalised; target unchanged. |
| 1 | 0 | Attacker collapses to $s_A$; target branch at $s_D$ removed and normalised. Pawn move is illegal (empty square) — attacker stays. |
| 1 | 1 | En passant succeeds; attacker collapses and advances; target collapses and is captured. |

---

### Pawn Promotion

When a pawn branch $(s, p) \in \mathcal{S}(\text{pawn})$ reaches the back rank, it is **automatically promoted to a queen**. No piece selection is available in the current implementation.

Promotion creates a **new, independent piece** — the queen — with state inherited from the pawn's full current branch distribution at promotion time:

$$\mathcal{S}(\text{queen}_{\text{new}}) = \mathcal{S}(\text{pawn at promotion time})$$

All entanglement links held by the pawn are **transferred** to the new queen:

$$\mathcal{E}[\text{queen}_{\text{new}}] \leftarrow \mathcal{E}[\text{pawn}]$$

**Consequences:**

- If a future observation on an entangled piece would have removed the pawn, the promoted **queen is removed instead**.
- The promoted queen is a **distinct piece identity** from every other queen on the board.
- The original pawn identity is removed; all of its remaining branches are now branches of the promoted queen.

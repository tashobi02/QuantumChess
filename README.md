
---
# ♟️ Quantum Chess

*A Quantum-Inspired Stochastic Chess Simulation*
> **Course:** CSE 4550 – Simulation & Modeling
---

## 📌 Overview

**Quantum Chess** is a quantum-inspired, stochastic reimagining of classical chess designed to demonstrate key **simulation and modeling concepts**.

Unlike traditional chess—which is fully deterministic—this project introduces **probability, uncertainty, and random state evolution**. Pieces may exist in multiple possible positions simultaneously, and outcomes are resolved probabilistically when interactions occur.

⚠️ This project does **not** simulate real quantum mechanics. Instead, it uses *quantum concepts as metaphors* to build an intuitive and educational stochastic simulation system.

---

## 🎯 Motivation

Real-world systems are rarely deterministic. From network traffic to physical systems, uncertainty is the rule—not the exception.

This project demonstrates how:

* Uncertainty can be modeled computationally
* Multiple system states can coexist
* Probabilistic outcomes can be resolved through simulation
* Complex interactions can be handled using event-driven logic

Chess provides a familiar framework, allowing the focus to remain on **modeling techniques rather than rules**.

---

## 🧠 Core Concepts (Quantum-Inspired)

### Superposition

A single chess piece can exist in multiple possible positions at once, each with an associated probability.

**Simulation view:**
One piece → multiple state possibilities

Example:

* Knight at c5 → 50%
* Knight at d4 → 50%

---

### Measurement (State Collapse)

When a capture or attack occurs, the probabilistic state collapses into a single definite outcome.

**Simulation view:**
Uncertainty resolves when an observable event happens.

---

### Entanglement

Two pieces can share a linked probabilistic state. Measuring or collapsing one piece immediately affects the other.

**Simulation view:**
State dependency between entities, modeled using graphs.

---

### Interference

Probabilities can reinforce or cancel each other when multiple paths lead to the same square.

Example:

* Bishop at b6 → 50%
* Bishop at g7 → 50%
* Both merge at d4 → 100%

---

## 🛠️ Simulation & Modeling Techniques Used

* **Stochastic Simulation** – probabilistic move resolution
* **State Space Modeling** – multiple board states
* **Probability Distributions** – piece position likelihoods
* **Monte Carlo Methods** – random collapse events
* **Event-Driven Simulation** – captures and attacks
* **Graph Modeling** – entanglement relationships

---

## 🧪 Technology Stack

**Language**

* Python 🐍

**Libraries**

* `pygame` – GUI & user interaction
* `numpy` – probability calculations
* `random` – stochastic events
* `networkx` – entanglement graphs
* `matplotlib` – probability visualization
* `dataclasses` – clean state modeling

## Setup Instructions

Follow the steps below to set up **Quantum Chess** locally.

### Prerequisites

* Python **3.10 or newer**
* Git
* Internet connection (for installing dependencies)

### 1. Clone the Repository

```bash
git clone https://github.com/tashobi02/QuantumChess.git
cd QuantumChess
```

---

### 2. Create and Activate a Virtual Environment

#### On **Linux / macOS**

```bash
python3 -m venv venv
source venv/bin/activate
```

#### On **Windows (PowerShell)**

```powershell
python -m venv venv
venv\Scripts\Activate.ps1
```

### On **Windows (Command Prompt)**

```cmd
python -m venv venv
venv\Scripts\activate
```

After activation, your terminal prompt should show `(venv)`.

---

### 3. Upgrade pip

Keeping `pip` updated avoids many installation issues.

#### Linux / macOS

```bash
pip install --upgrade pip
```

#### Windows

```powershell
python -m pip install --upgrade pip
```

---

### 4. Install Project Dependencies

```bash
pip install -r requirements.txt
pip install --upgrade pip
```

---

### 5. Run the Project

```bash
python main.py
```

A Pygame window should open, launching the **Quantum Chess** simulation.

### 6. Run Higher-Quality Bot Matches (Optional)

The project now exposes one gameplay bot mode (`heuristic_v2`) for simpler and more consistent matches.

Use the CLI to run automated matches with an explicit think-time budget:

```bash
python main.py --cli simulate --white heuristic_v2 --black heuristic_v2 --games 8 --move-time-limit-ms 250 --max-full-moves 80
```

Current controller guidance:

* `heuristic_v2` is the public gameplay bot mode.
* `heuristic_v2` evaluates moves using strict 2-ply maximin (best worst-case outcome).
* `mcts_v1` remains in the codebase for separate testing/experiments.

For faster matches, lower the move budget:

```bash
python main.py --cli simulate --white heuristic_v2 --black heuristic_v2 --games 8 --move-time-limit-ms 120 --max-full-moves 80
```

---

This setup section is intentionally explicit because:

* virtual environments avoid version conflicts,
* Python behaves slightly differently across OSes,
* and instructors often copy steps verbatim.

## 📜 License

This project is for **academic and educational purposes** under CSE 4550.

---

Chess is deterministic. Reality isn’t. This project lives in that gap.

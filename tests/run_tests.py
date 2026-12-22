"""Thin wrapper around pytest.

Usage:
  python tests/run_tests.py          # whole suite
  python tests/run_tests.py SUITE    # one of: database, assets, ai, quantumdb
"""

import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
SUITES = {
	"database": "test_database.py",
	"db": "test_database.py",
	"assets": "test_assets.py",
	"asset": "test_assets.py",
	"ai": "test_ai_simulation.py",
	"quantumdb": "test_quantum_database.py",
	"quantum_database": "test_quantum_database.py",
	"qdb": "test_quantum_database.py",
}


def main(argv: list[str]) -> int:
	if not argv:
		return pytest.main(["-q", str(TESTS_DIR)])
	name = argv[0].lower()
	if name in SUITES:
		return pytest.main(["-q", str(TESTS_DIR / SUITES[name])])
	print(__doc__)
	return 0 if name in {"-h", "--help", "help"} else 1


if __name__ == "__main__":
	sys.exit(main(sys.argv[1:]))

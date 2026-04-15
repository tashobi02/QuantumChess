"""Test runner for Quantum Chess test suite.

Run all tests or specific test modules.
"""

import sys
from pathlib import Path

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))


def run_all_tests():
	"""Run all test modules."""
	print("\n" + "="*70)
	print("  QUANTUM CHESS TEST SUITE")
	print("="*70)
	
	all_passed = True
	
	# Run database tests
	print("\n📦 Running Database Tests...")
	print("-" * 70)
	try:
		from tests.test_database import run_all_tests as run_db_tests
		if not run_db_tests():
			all_passed = False
	except Exception as e:
		print(f"❌ Database tests failed: {e}")
		import traceback
		traceback.print_exc()
		all_passed = False
	
	# Run asset tests
	print("\n🎨 Running Asset Tests...")
	print("-" * 70)
	try:
		from tests.test_assets import test_assets
		test_assets()
	except Exception as e:
		print(f"❌ Asset tests failed: {e}")
		import traceback
		traceback.print_exc()
		all_passed = False

	# Run AI simulation tests
	print("\n🤖 Running AI Simulation Tests...")
	print("-" * 70)
	try:
		from tests.test_ai_simulation import run_all_tests as run_ai_tests
		if not run_ai_tests():
			all_passed = False
	except Exception as e:
		print(f"❌ AI simulation tests failed: {e}")
		import traceback
		traceback.print_exc()
		all_passed = False

	# Run quantum database tests
	print("\n🗃️ Running Quantum Database Tests...")
	print("-" * 70)
	try:
		from tests.test_quantum_database import run_all_tests as run_quantum_db_tests
		if not run_quantum_db_tests():
			all_passed = False
	except Exception as e:
		print(f"❌ Quantum database tests failed: {e}")
		import traceback
		traceback.print_exc()
		all_passed = False
	
	# Final summary
	print("\n" + "="*70)
	if all_passed:
		print("  ✅ ALL TEST SUITES PASSED")
	else:
		print("  ❌ SOME TESTS FAILED")
	print("="*70 + "\n")
	
	return all_passed


def run_specific_test(test_name: str):
	"""Run a specific test module.
	
	Args:
		test_name: Name of test module ('database', 'assets', 'ai', 'quantumdb')
	"""
	test_name = test_name.lower()
	
	if test_name == 'database' or test_name == 'db':
		print("\n📦 Running Database Tests...")
		print("-" * 70)
		from tests.test_database import run_all_tests
		return run_all_tests()
	
	elif test_name == 'assets' or test_name == 'asset':
		print("\n🎨 Running Asset Tests...")
		print("-" * 70)
		from tests.test_assets import test_assets
		test_assets()
		return True

	elif test_name == 'ai':
		print("\n🤖 Running AI Simulation Tests...")
		print("-" * 70)
		from tests.test_ai_simulation import run_all_tests
		return run_all_tests()

	elif test_name in {'quantumdb', 'quantum_database', 'qdb'}:
		print("\n🗃️ Running Quantum Database Tests...")
		print("-" * 70)
		from tests.test_quantum_database import run_all_tests
		return run_all_tests()
	
	else:
		print(f"Unknown test module: {test_name}")
		print("Available tests: database, assets, ai, quantumdb")
		return False


def print_usage():
	"""Print usage information."""
	print("\nQuantum Chess Test Runner")
	print("\nUsage:")
	print("  python -m tests.run_tests              # Run all tests")
	print("  python -m tests.run_tests database     # Run database tests")
	print("  python -m tests.run_tests assets       # Run asset tests")
	print("  python -m tests.run_tests ai           # Run AI simulation tests")
	print("  python -m tests.run_tests quantumdb    # Run quantum database tests")
	print("\nOr run individual test files:")
	print("  python -m tests.test_database")
	print("  python -m tests.test_assets")
	print("  python -m tests.test_ai_simulation")
	print("  python -m tests.test_quantum_database")
	print()


def main():
	"""Main entry point for test runner."""
	if len(sys.argv) > 1:
		if sys.argv[1] in ['--help', '-h', 'help']:
			print_usage()
			return
		
		# Run specific test
		test_name = sys.argv[1]
		success = run_specific_test(test_name)
		sys.exit(0 if success else 1)
	else:
		# Run all tests
		success = run_all_tests()
		sys.exit(0 if success else 1)


if __name__ == "__main__":
	main()

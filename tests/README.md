# Quantum Chess Test Suite

This directory contains all automated tests for the Quantum Chess project.

## Test Files

### 📦 `test_database.py`
Tests SQLite database integration:
- Database initialization
- Game tracking and recording
- Move storage
- Player statistics
- Saved game functionality
- Data retrieval
- Completed-vs-incomplete game filtering
- Check/checkmate move-flag correctness
- Uses an isolated temporary SQLite DB per test (does not mutate `data/quantum_chess.db`)

### 🎨 `test_assets.py`
Tests asset loading system:
- Board image loading
- Piece sprite loading (SVG to PNG conversion)
- Sound effect loading
- Asset enumeration
- Fallback mechanisms

### 🔧 `run_tests.py`
Test runner that executes all test modules or specific tests.

## Running Tests

### Run All Tests
```bash
# From project root
python -m tests.run_tests

# Or directly
cd tests && python run_tests.py
```

### Run Specific Tests
```bash
# Database tests only
python -m tests.run_tests database

# Asset tests only
python -m tests.run_tests assets
```

### Run Individual Test Files
```bash
# Database tests
python -m tests.test_database

# Asset tests
python -m tests.test_assets
```

## Test Structure

Each test file follows this structure:

```python
"""Test module description."""

import sys
from pathlib import Path

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from backend.module import SomeClass


def test_feature_one():
    """Test a specific feature."""
    # Setup
    # Execute
    # Verify
    assert True


def run_all_tests():
    """Run all tests in this module."""
    test_feature_one()
    test_feature_two()
    # ...
    return True


if __name__ == "__main__":
    run_all_tests()
```

## Expected Output

### All Tests Passing
```
============================================================
  QUANTUM CHESS TEST SUITE
============================================================

📦 Running Database Tests...
----------------------------------------------------------------------
Testing database initialization...
✓ Database initialized
  - Completed games: 0
  - Players: 0
  - Total moves: 0

Testing game tracking...
✓ Started game #1
  Move 1: e2-e4
  Move 2: e7-e5
  Move 3: g1-f3
✓ Completed game in 120 seconds

...

============================================================
  ALL TESTS PASSED ✓
============================================================
```

### Test Failure
```
❌ TEST FAILED: database is locked
Traceback (most recent call last):
  ...
```

## Adding New Tests

To add a new test module:

1. **Create test file** in `tests/` directory:
   ```python
   # tests/test_newfeature.py
   """Tests for new feature."""
   
   import sys
   from pathlib import Path
   sys.path.insert(0, str(Path(__file__).parent.parent))
   
   def test_new_feature():
       """Test the new feature."""
       # Your test code
       print("✓ Test passed")
   
   def run_all_tests():
       test_new_feature()
       return True
   
   if __name__ == "__main__":
       run_all_tests()
   ```

2. **Update test runner** (`run_tests.py`):
   - Add import for your test module
   - Add test execution in `run_all_tests()`
   - Add option in `run_specific_test()` if needed

3. **Update this README** with test description

## Dependencies

### Required for All Tests
- Python 3.10+
- All backend modules (state, engine, database)

### Additional for Asset Tests
- pygame
- cairosvg (for SVG rendering)

### Installing Test Dependencies
```bash
pip install pygame cairosvg
```

## Continuous Integration

Tests should be run:
- Before committing code
- After adding new features
- When fixing bugs
- Before releases

## Test Coverage

Current test coverage:
- ✅ Database operations (CRUD)
- ✅ Asset loading (images, sounds)
- ✅ Game tracking
- ✅ Move recording
- ✅ Player statistics
- ✅ Check/Checkmate move flags (database recording)
- ✅ Completed vs incomplete game accounting
- 🔄 Broader move-validation matrix (to be expanded)

## Debugging Tests

### Verbose Output
Tests print detailed information during execution. No special flags needed.

### Running with Python Debugger
```bash
python -m pdb -m tests.test_database
```

### Checking Database State
After running database tests:
```bash
# View database contents
python -m backend.db_viewer dbstats
python -m backend.db_viewer games
```

## Best Practices

1. **Keep tests independent** - Each test should be able to run standalone
2. **Clean up after tests** - Use cleanup functions or context managers
3. **Use descriptive names** - Test function names should describe what they test
4. **Print clear messages** - Use ✓ for success, ✗ for failure
5. **Test edge cases** - Don't just test the happy path
6. **Document test purpose** - Add docstrings explaining what each test verifies

## Troubleshooting

### Import Errors
Make sure you're running tests from the project root or using the test runner.

### Database Locked
Database tests use a temporary DB file. If you still see lock errors, check for stale test processes.

### Pygame Display Error
Asset tests require a display. If running headless, set:
```bash
export SDL_VIDEODRIVER=dummy
```

### Missing Assets
Ensure all assets are properly installed in `assets/fromLichess/`

## Contributing

When adding new features:
1. Write tests first (TDD approach)
2. Ensure all existing tests still pass
3. Add documentation for new tests
4. Update this README if adding new test categories

---

**Note:** This test suite is designed for development testing. For production deployment, consider adding unit tests with pytest or unittest framework.

import sys
from pathlib import Path

from frontend.cli import run_cli


def _print_section(title: str, items: list[str]) -> None:
	print(f"\n{title}")
	if not items:
		print("  (empty)")
		return
	for item in items:
		print(f"  - {item}")


def _list_directory(relative_path: str) -> list[str]:
	base_dir = Path(__file__).parent / relative_path
	if not base_dir.exists():
		return []
	return sorted(
		child.name
		for child in base_dir.iterdir()
		if child.is_file() and not child.name.startswith("__")
	)


def _print_project_info() -> None:
	backend_items = _list_directory("backend")
	frontend_items = _list_directory("frontend")

	print("Quantum Chess Project Overview")
	_print_section("Backend modules:", backend_items)
	_print_section("Frontend modules:", frontend_items)

	print("\nHow to run:")
	print("  - CLI mode:    python main.py --cli --help")
	print("  - GUI mode:    python main.py --gui")
	print("  - Project info: python main.py --info")


def main() -> None:
	if "--cli" in sys.argv:
		cli_args = [arg for arg in sys.argv[1:] if arg != "--cli"]
		run_cli(cli_args)
		return
	if "--info" in sys.argv or "--help" in sys.argv:
		_print_project_info()
		return
	# Lazy import to avoid pygame dependency during tests.
	from frontend.pygame_gui import run_pygame_gui

	run_pygame_gui()


if __name__ == "__main__":
	main()

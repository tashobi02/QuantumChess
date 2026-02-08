import sys

from quantum_chess.interface.cli import run_cli


def main():
	if '--gui' in sys.argv:
		# lazy import to avoid pygame dependency during tests
		from quantum_chess.interface.pygame_gui import run_pygame_gui
		run_pygame_gui()
	else:
		run_cli()


if __name__ == '__main__':
	main()
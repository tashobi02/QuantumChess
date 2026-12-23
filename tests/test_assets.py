"""The shipped board, piece images and sounds load, and a missing file has a fallback."""

import os
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame
import pytest

from backend.state import Color, PieceType
from frontend.assets import AssetLoader

EVERY_PIECE = {(piece_type, color) for piece_type in PieceType for color in Color}


@pytest.fixture
def loader():
	pygame.init()
	pygame.display.set_mode((64, 64))  # image conversion needs a window
	return AssetLoader()


def _forbid(monkeypatch, loader, fallback: str) -> None:
	monkeypatch.setattr(loader, fallback, lambda *args: pytest.fail(f"{fallback}{args} was used"))


def test_default_piece_set_gives_twelve_different_images(loader, monkeypatch) -> None:
	_forbid(monkeypatch, loader, "_create_placeholder_piece")

	loader.load_pieces(loader.current_piece_set)

	assert set(loader.piece_sprites) == EVERY_PIECE
	assert len({pygame.image.tobytes(sprite, "RGBA") for sprite in loader.piece_sprites.values()}) == 12


def test_default_board_loads(loader, monkeypatch) -> None:
	_forbid(monkeypatch, loader, "_generate_simple_board")

	board = loader.load_board("blue.png")

	assert loader.get_board() is board
	assert loader.get_board((320, 320)).get_size() == (320, 320)


def test_asset_lists_contain_the_defaults(loader) -> None:
	assert loader.current_board in loader.list_available_boards()
	assert loader.current_piece_set in loader.list_available_piece_sets()


@pytest.mark.parametrize("content", [None, b"not a png"], ids=["missing", "unreadable"])
def test_board_that_cannot_load_is_replaced_by_a_plain_one(loader, tmp_path, content) -> None:
	loader.load_board("blue.png")
	blue = pygame.image.tobytes(loader.get_board((320, 320)), "RGB")
	board_dir = tmp_path / "images" / "board"
	board_dir.mkdir(parents=True)
	if content is not None:
		(board_dir / "other.png").write_bytes(content)
	loader.assets_dir = tmp_path

	plain = loader.load_board("other.png")

	assert loader.get_board() is plain
	assert pygame.image.tobytes(loader.get_board((320, 320)), "RGB") != blue


def test_unknown_piece_set_falls_back_to_the_default_images(loader, monkeypatch) -> None:
	_forbid(monkeypatch, loader, "_create_placeholder_piece")

	loader.load_pieces("no-such-set")

	assert set(loader.piece_sprites) == EVERY_PIECE


def test_missing_piece_files_get_placeholders(loader, tmp_path) -> None:
	loader.assets_dir = tmp_path

	loader.load_pieces()

	assert set(loader.piece_sprites) == EVERY_PIECE
	assert all(sprite.get_bounding_rect().width > 0 for sprite in loader.piece_sprites.values())


@pytest.mark.parametrize("error", [
	"ModuleNotFoundError(\"No module named 'cairosvg'\")",
	"OSError('no library called \"cairo-2\" was found')",
], ids=["no-package", "no-system-library"])
def test_pieces_get_placeholders_when_cairo_is_missing(loader, tmp_path, monkeypatch, error) -> None:
	(tmp_path / "cairosvg.py").write_text(f"raise {error}")
	monkeypatch.syspath_prepend(tmp_path)
	monkeypatch.delitem(sys.modules, "cairosvg", raising=False)

	loader.load_pieces()

	assert set(loader.piece_sprites) == EVERY_PIECE
	assert len({pygame.image.tobytes(sprite, "RGBA") for sprite in loader.piece_sprites.values()}) == 12


def test_every_game_sound_loads(loader) -> None:
	pygame.mixer.init()

	loader.load_sounds()

	loaded = {name for name, sound in loader.sounds.items() if sound}
	assert loaded == {"move", "capture", "select", "check", "checkmate"}

import os
import sys

# Ensure project root is on sys.path
ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.abspath(ROOT))

import pygame
from quantum_chess.board import Board
from quantum_chess.interface.pygame_gui import _find_asset
from quantum_chess.interface.pygame_gui import FILES, RANKS, square_to_coords


def render_snapshot(out_path="gui_snapshot.png", size=640):
    # Use SDL dummy video driver for headless rendering
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    pygame.init()
    screen = pygame.display.set_mode((size, size))
    sq_size = size // 8

    board = Board()

    # load sprites if any (accept multiple filename patterns)
    sprites = {}
    letters = {"king": "K", "queen": "Q", "rook": "R", "bishop": "B", "knight": "N", "pawn": "P"}
    for color in ("white", "black"):
        for p, letter in letters.items():
            candidates = [f"{color}_{p}.png"]
            if color == 'white':
                candidates += [f"{letter}.png", f"{letter.lower()}.png"]
            else:
                candidates += [f"b{letter}.png", f"b{letter.lower()}.png"]

            for name in candidates:
                path = _find_asset(name)
                if path:
                    try:
                        img = pygame.image.load(path).convert_alpha()
                        sprites[f"{color}_{p}"] = img
                        break
                    except Exception:
                        continue

    font = pygame.font.SysFont(None, 28)

    # draw background
    for r_idx, r in enumerate(reversed(RANKS)):
        for f_idx, f in enumerate(FILES):
            x = f_idx * sq_size
            y = r_idx * sq_size
            light = (f_idx + r_idx) % 2 == 0
            color = (240, 217, 181) if light else (181, 136, 99)
            pygame.draw.rect(screen, color, (x, y, sq_size, sq_size))

    # draw pieces
    for sq, piece in board.board.items():
        if piece is None:
            continue
        fx, fy = square_to_coords(sq)
        x = fx * sq_size
        y = (7 - fy) * sq_size
        key = f"{piece.color}_{piece.piece_type}"
        if key in sprites:
            img = sprites[key]
            img_s = pygame.transform.smoothscale(img, (sq_size, sq_size))
            screen.blit(img_s, (x, y))
        else:
            txt = piece.symbol()
            surf = font.render(txt, True, (0, 0, 0) if piece.color == 'white' else (255, 255, 255))
            tx = x + (sq_size - surf.get_width()) // 2
            ty = y + (sq_size - surf.get_height()) // 2
            screen.blit(surf, (tx, ty))

    # save
    pygame.image.save(screen, out_path)
    pygame.quit()


if __name__ == '__main__':
    out = os.path.join(os.path.dirname(__file__), "..", "gui_snapshot.png")
    render_snapshot(os.path.abspath(out))

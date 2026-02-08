import os
from typing import Dict, Tuple, Optional

from ..board import Board, FILES, RANKS, square_to_coords, coords_to_square


ASSETS_DIRS = [
    os.path.join(os.path.dirname(__file__), "assets"),
    os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets"),
]


def _find_asset(path: str) -> Optional[str]:
    for d in ASSETS_DIRS:
        candidate = os.path.join(d, path)
        if os.path.isfile(candidate):
            return candidate
    return None


def run_pygame_gui():
    import pygame

    pygame.init()
    size = 640
    screen = pygame.display.set_mode((size, size))
    pygame.display.set_caption("Quantum Chess (Classical Mode)")
    clock = pygame.time.Clock()

    board = Board()

    # try load sprites
    sprites: Dict[str, pygame.Surface] = {}
    for color in ("white", "black"):
        for p in ("king", "queen", "rook", "bishop", "knight", "pawn"):
            name = f"{color}_{p}.png"
            path = _find_asset(name)
            if path:
                try:
                    img = pygame.image.load(path).convert_alpha()
                    sprites[f"{color}_{p}"] = img
                except Exception:
                    pass

    font = pygame.font.SysFont(None, 28)

    selected: Optional[str] = None
    legal_targets = set()

    def draw_board():
        sq_size = size // 8
        for r_idx, r in enumerate(reversed(RANKS)):
            for f_idx, f in enumerate(FILES):
                x = f_idx * sq_size
                y = r_idx * sq_size
                light = (f_idx + r_idx) % 2 == 0
                color = (240, 217, 181) if light else (181, 136, 99)
                pygame.draw.rect(screen, color, (x, y, sq_size, sq_size))

        # highlight legal targets
        for tgt in legal_targets:
            fx, fy = square_to_coords(tgt)
            # convert rank index to drawing coord
            y = (7 - fy) * (size // 8)
            x = fx * (size // 8)
            pygame.draw.rect(screen, (0, 255, 0, 80), (x, y, size // 8, size // 8), 4)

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

    running = True
    while running:
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                mx, my = event.pos
                sq_size = size // 8
                fx = mx // sq_size
                fy = 7 - (my // sq_size)
                if 0 <= fx < 8 and 0 <= fy < 8:
                    sq = coords_to_square(fx, fy)
                    piece = board.get_piece(sq)
                    if selected is None:
                        if piece and piece.color == board.turn:
                            selected = sq
                            # compute legal moves for this piece
                            legal_targets = {t for f, t in board.generate_all_legal_moves(board.turn) if f == selected}
                    else:
                        # attempt move
                        if (selected, sq) in board.generate_all_legal_moves(board.turn):
                            board.move(selected, sq)
                        selected = None
                        legal_targets = set()

        screen.fill((0, 0, 0))
        draw_board()
        pygame.display.flip()
        clock.tick(30)

    pygame.quit()

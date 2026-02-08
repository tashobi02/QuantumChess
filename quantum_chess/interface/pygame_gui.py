import os
from typing import Dict, Tuple, Optional

from ..board import Board, FILES, RANKS, square_to_coords, coords_to_square


ASSETS_DIRS = [
    os.path.join(os.path.dirname(__file__), "assets"),
    os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets"),
]


def _find_asset(path: str) -> Optional[str]:
    for d in ASSETS_DIRS:
        # direct candidate
        candidate = os.path.join(d, path)
        if os.path.isfile(candidate):
            return candidate
        # walk recursively to find in subfolders (e.g., assets/Pieces/)
        if os.path.isdir(d):
            for root, _, files in os.walk(d):
                if path in files:
                    return os.path.join(root, path)
    return None


def run_pygame_gui():
    import pygame

    pygame.init()
    board_px = 640
    panel_px = 200
    size = (board_px + panel_px, board_px)
    screen = pygame.display.set_mode(size)
    pygame.display.set_caption("Quantum Chess (Classical Mode)")
    clock = pygame.time.Clock()

    board = Board()

    # try load sprites
    # sprite cache: original surfaces and scaled-by-size cache
    sprites_raw: Dict[str, pygame.Surface] = {}
    sprites_cache: Dict[int, Dict[str, pygame.Surface]] = {}

    def _load_raw_sprites():
        letters = {"king": "K", "queen": "Q", "rook": "R", "bishop": "B", "knight": "N", "pawn": "P"}
        for color in ("white", "black"):
            for p in ("king", "queen", "rook", "bishop", "knight", "pawn"):
                candidates = []
                # prefer explicit color_name
                candidates.append(f"{color}_{p}.png")
                # accept single-letter files like K.png and black variants like bK.png
                letter = letters[p]
                if color == 'white':
                    candidates.append(f"{letter}.png")
                    candidates.append(f"{letter.lower()}.png")
                else:
                    candidates.append(f"b{letter}.png")
                    candidates.append(f"b{letter.lower()}.png")

                for name in candidates:
                    path = _find_asset(name)
                    if path:
                        try:
                            img = pygame.image.load(path).convert_alpha()
                            sprites_raw[f"{color}_{p}"] = img
                            break
                        except Exception:
                            continue

    def _get_scaled_sprites(sq_size: int) -> Dict[str, pygame.Surface]:
        # return cached scaled sprites for the given square size
        if sq_size in sprites_cache:
            return sprites_cache[sq_size]
        scaled: Dict[str, pygame.Surface] = {}
        for key, img in sprites_raw.items():
            try:
                img_s = pygame.transform.smoothscale(img, (sq_size, sq_size))
                scaled[key] = img_s
            except Exception:
                continue
        sprites_cache[sq_size] = scaled
        return scaled

    _load_raw_sprites()

    font = pygame.font.SysFont(None, 24)
    small_font = pygame.font.SysFont(None, 18)

    def _move_to_san(from_sq: str, to_sq: str, promotion: Optional[str] = None) -> str:
        """Generate SAN for a tentative move (does not leave the move applied).

        Uses board.make_move/undo to determine check/+/# and uses legal move generation
        for disambiguation.
        """
        p = board.get_piece(from_sq)
        assert p is not None
        color = p.color
        dest_piece = board.get_piece(to_sq)
        is_capture = dest_piece is not None or (p.piece_type == 'pawn' and to_sq == board.en_passant)

        fx, fy = square_to_coords(from_sq)
        tx, ty = square_to_coords(to_sq)

        # castling
        if p.piece_type == 'king' and abs(tx - fx) == 2:
            if tx > fx:
                san_base = 'O-O'
            else:
                san_base = 'O-O-O'
        else:
            if p.piece_type == 'pawn':
                if is_capture:
                    san_base = f"{from_sq[0]}x{to_sq}"
                else:
                    san_base = f"{to_sq}"
                if promotion:
                    san_base += f"={promotion[0].upper()}"
            else:
                letter = {'king':'K','queen':'Q','rook':'R','bishop':'B','knight':'N'}[p.piece_type]
                # gather same-piece legal movers to destination for disambiguation
                legal = board.generate_all_legal_moves(color)
                candidates = [f for f, t in legal if t == to_sq and board.get_piece(f) and board.get_piece(f).piece_type == p.piece_type]
                disamb = ''
                if len(candidates) > 1:
                    files = [c[0] for c in candidates]
                    ranks = [c[1] for c in candidates]
                    if len(set(files)) > 1:
                        disamb = from_sq[0]
                    elif len(set(ranks)) > 1:
                        disamb = from_sq[1]
                    else:
                        disamb = from_sq
                san_base = f"{letter}{disamb}{'x' if is_capture else ''}{to_sq}"

        # check/checkmate suffix: simulate move briefly
        try:
            undo = board.make_move(from_sq, to_sq, promotion=promotion)
        except AssertionError:
            return san_base
        opp = board.turn
        if board.is_checkmate(opp):
            san = san_base + '#'
        elif board.is_in_check(opp):
            san = san_base + '+'
        else:
            san = san_base
        board.undo_move(undo)
        return san

    selected: Optional[str] = None
    legal_targets = set()
    last_move = None

    # dragging state for draggable pieces
    dragging = False
    drag_from = None
    drag_surf: Optional[pygame.Surface] = None
    drag_offset = (0, 0)
    drag_pos = (0, 0)
    # arrow drawing state
    # arrows: list of dict {from, to, color, style('solid'|'dashed'), alpha, ttl(ms,0=inf), created}
    arrows = []
    arrow_start = None
    drawing_arrow = False
    arrow_current_pos = (0, 0)

    # premove state (from_sq, to_sq, color)
    premove = None

    # move history stack (stores undo records and a display-friendly tuple)
    move_history = []  # list of (display_text, undo_record)

    # promotion dialog state
    promotion_pending: Optional[tuple] = None  # (from_sq, to_sq)
    promotion_choices = ['queen', 'rook', 'bishop', 'knight']
    promotion_rects = []

    # animation helper
    def animate_move(from_sq, to_sq, piece_surf, capture=False):
        sq_size = board_px // 8
        fx, fy = square_to_coords(from_sq)
        tx, ty = square_to_coords(to_sq)
        start_x = fx * sq_size
        start_y = (7 - fy) * sq_size
        end_x = tx * sq_size
        end_y = (7 - ty) * sq_size
        steps = 8
        for i in range(1, steps + 1):
            t = i / steps
            ix = int(start_x + (end_x - start_x) * t)
            iy = int(start_y + (end_y - start_y) * t)
            screen.fill((0, 0, 0))
            # draw board background and pieces except moving piece
            draw_board(exclude_sq=from_sq if not capture else None, moving_surface=piece_surf, moving_pos=(ix, iy))
            if piece_surf:
                screen.blit(piece_surf, (ix, iy))
            draw_panel()
            pygame.display.flip()
            clock.tick(60)


    def draw_board(exclude_sq=None, moving_sq=None, moving_surface=None, moving_pos=None):
        sq_size = board_px // 8
        # draw squares
        for r_idx, r in enumerate(reversed(RANKS)):
            for f_idx, f in enumerate(FILES):
                x = f_idx * sq_size
                y = r_idx * sq_size
                light = (f_idx + r_idx) % 2 == 0
                color = (240, 217, 181) if light else (181, 136, 99)
                pygame.draw.rect(screen, color, (x, y, sq_size, sq_size))

        # highlight legal targets with a pulsing, styled overlay
        if legal_targets:
            import math
            overlay_moves = pygame.Surface((board_px, board_px), pygame.SRCALPHA)
            now = pygame.time.get_ticks()
            pulse = (math.sin(now / 360.0) + 1.0) * 0.5  # 0..1
            for tgt in legal_targets:
                fx, fy = square_to_coords(tgt)
                x = fx * sq_size
                y = (7 - fy) * sq_size
                cx = x + sq_size // 2
                cy = y + sq_size // 2
                # pulsing radius
                base_r = int(sq_size * 0.28)
                r = max(6, int(base_r * (0.9 + 0.2 * pulse)))
                target_piece = board.get_piece(tgt)
                if target_piece:
                    fill = (220, 60, 60, int(140 + 60 * pulse))
                    ring = (255, 80, 80, int(200 + 40 * pulse))
                else:
                    fill = (0, 180, 0, int(100 + 100 * pulse))
                    ring = (0, 200, 0, int(200 + 40 * pulse))
                pygame.draw.circle(overlay_moves, fill, (cx, cy), r)
                pygame.draw.circle(overlay_moves, ring, (cx, cy), r, max(2, sq_size // 20))
                if target_piece:
                    # draw a small white X to indicate capture
                    off = max(4, r // 2)
                    w = max(2, sq_size // 30)
                    pygame.draw.line(overlay_moves, (255, 255, 255, 220), (cx - off, cy - off), (cx + off, cy + off), w)
                    pygame.draw.line(overlay_moves, (255, 255, 255, 220), (cx - off, cy + off), (cx + off, cy - off), w)
            screen.blit(overlay_moves, (0, 0))

        # draw pieces
        scaled_sprites = _get_scaled_sprites(sq_size)
        for sq, piece in board.board.items():
            if sq == exclude_sq:
                continue
            if piece is None:
                continue
            fx, fy = square_to_coords(sq)
            x = fx * sq_size
            y = (7 - fy) * sq_size
            key = f"{piece.color}_{piece.piece_type}"
            if key in scaled_sprites:
                img_s = scaled_sprites[key]
                screen.blit(img_s, (x, y))
            else:
                txt = piece.symbol()
                surf = font.render(txt, True, (0, 0, 0) if piece.color == 'white' else (255, 255, 255))
                tx = x + (sq_size - surf.get_width()) // 2
                ty = y + (sq_size - surf.get_height()) // 2
                screen.blit(surf, (tx, ty))

        # if there's a moving surface (animation or drag), draw it on top
        if moving_surface and moving_pos:
            try:
                screen.blit(moving_surface, moving_pos)
            except Exception:
                pass

        # draw arrows on top of pieces (render to an overlay so we can use alpha)
        if arrows:
            overlay = pygame.Surface((board_px, board_px), pygame.SRCALPHA)
            now = pygame.time.get_ticks()
            new_arrows = []
            for a in arrows:
                fr = a['from']
                to = a['to']
                col = a.get('color', 'white')
                style = a.get('style', 'solid')
                alpha = a.get('alpha', 200)
                ttl = a.get('ttl', 0)
                created = a.get('created', now)
                if ttl and ttl > 0:
                    elapsed = now - created
                    if elapsed >= ttl:
                        continue
                    alpha = int(alpha * max(0.0, 1.0 - (elapsed / ttl)))

                fx, fy = square_to_coords(fr)
                tx, ty = square_to_coords(to)
                x1 = fx * sq_size + sq_size // 2
                y1 = (7 - fy) * sq_size + sq_size // 2
                x2 = tx * sq_size + sq_size // 2
                y2 = (7 - ty) * sq_size + sq_size // 2
                clr_base = (50, 160, 255) if col == 'white' else (255, 120, 80)
                clr = (clr_base[0], clr_base[1], clr_base[2], alpha)
                thickness = max(3, sq_size // 16)
                head_len = max(8, sq_size // 6)

                # draw dashed or solid line
                if style == 'dashed':
                    # compute segments along vector
                    import math
                    dx = x2 - x1
                    dy = y2 - y1
                    dist = math.hypot(dx, dy)
                    if dist < 1:
                        continue
                    ux = dx / dist
                    uy = dy / dist
                    dash = max(6, sq_size // 6)
                    gap = dash
                    drawn = 0
                    while drawn < dist - head_len:
                        seg_len = min(dash, dist - head_len - drawn)
                        sx = x1 + ux * drawn
                        sy = y1 + uy * drawn
                        ex = sx + ux * seg_len
                        ey = sy + uy * seg_len
                        pygame.draw.line(overlay, clr, (sx, sy), (ex, ey), thickness)
                        drawn += seg_len + gap
                else:
                    try:
                        import math
                        dx = x2 - x1
                        dy = y2 - y1
                        dist = math.hypot(dx, dy)
                        if dist > 0:
                            ux = dx / dist
                            uy = dy / dist
                            endx = x2 - ux * head_len
                            endy = y2 - uy * head_len
                            pygame.draw.line(overlay, clr, (x1, y1), (endx, endy), thickness)
                        else:
                            pygame.draw.line(overlay, clr, (x1, y1), (x2, y2), thickness)
                    except Exception:
                        try:
                            pygame.draw.line(overlay, clr, (x1, y1), (x2, y2), thickness)
                        except Exception:
                            pass

                # compute arrowhead points using unit vector
                try:
                    import math
                    dx = x2 - x1
                    dy = y2 - y1
                    dist = math.hypot(dx, dy)
                    if dist > 0:
                        ux = dx / dist
                        uy = dy / dist
                        bx = x2 - ux * head_len
                        by = y2 - uy * head_len
                        # perpendicular
                        px = -uy
                        py = ux
                        p1 = (x2, y2)
                        p2 = (bx + px * (head_len // 2), by + py * (head_len // 2))
                        p3 = (bx - px * (head_len // 2), by - py * (head_len // 2))
                        pygame.draw.polygon(overlay, clr, [p1, p2, p3])
                except Exception:
                    pass

                # keep arrow if not expired
                a['alpha'] = alpha
                new_arrows.append(a)
            arrows[:] = new_arrows
            screen.blit(overlay, (0, 0))

        # draw premove overlay if present
        if premove:
            fr, to, col = premove
            fx, fy = square_to_coords(fr)
            tx, ty = square_to_coords(to)
            x1 = fx * sq_size + sq_size // 2
            y1 = (7 - fy) * sq_size + sq_size // 2
            x2 = tx * sq_size + sq_size // 2
            y2 = (7 - ty) * sq_size + sq_size // 2
            pygame.draw.line(screen, (255, 255, 0), (x1, y1), (x2, y2), max(3, sq_size // 20))

        # draw selection
        if selected:
            fx, fy = square_to_coords(selected)
            x = fx * sq_size
            y = (7 - fy) * sq_size
            pygame.draw.rect(screen, (50, 100, 255), (x, y, sq_size, sq_size), 3)

        # highlight last move squares
        if last_move:
            f, t = last_move
            for sq in (f, t):
                fx, fy = square_to_coords(sq)
                x = fx * sq_size
                y = (7 - fy) * sq_size
                pygame.draw.rect(screen, (200, 200, 50), (x+2, y+2, sq_size-4, sq_size-4), 3)

    def draw_panel():
        panel_x = board_px
        pygame.draw.rect(screen, (30, 30, 30), (panel_x, 0, panel_px, board_px))
        title = font.render('Moves', True, (230, 230, 230))
        screen.blit(title, (panel_x + 12, 8))
        y = 40
        for i, (txt, _) in enumerate(move_history[-20:]):
            line = small_font.render(f"{len(move_history)-len(move_history[-20:])+i+1}. {txt}", True, (200, 200, 200))
            screen.blit(line, (panel_x + 8, y))
            y += 22
        hint = small_font.render('U: undo    S: screenshot    G: export PGN', True, (200,200,200))
        screen.blit(hint, (panel_x + 8, board_px - 28))
        # show premove if present
        if premove:
            pf, pt, pcol = premove
            pretxt = small_font.render(f'Premove: {pf}->{pt}', True, (255, 230, 80))
            screen.blit(pretxt, (panel_x + 8, board_px - 52))

        promotion_rects.clear()
        # Draw a centered promotion overlay when needed
        if promotion_pending:
            fr, to = promotion_pending
            choices = promotion_choices
            # overlay backdrop
            overlay = pygame.Surface((board_px, board_px), pygame.SRCALPHA)
            overlay.fill((0, 0, 0, 160))
            screen.blit(overlay, (0, 0))

            w = max(48, board_px // 12)
            h = w
            gap = 12
            total_w = len(choices) * w + (len(choices) - 1) * gap
            start_x = board_px//2 - total_w//2
            y = board_px//2 - h//2

            mx, my = pygame.mouse.get_pos()
            # draw choice boxes with piece thumbnails if available
            scaled_sprites = _get_scaled_sprites(w)
            for idx, choice in enumerate(choices):
                rx = start_x + idx * (w + gap)
                r = pygame.Rect(rx, y, w, h)
                is_hover = r.collidepoint(mx, my)
                bg = (80, 80, 80) if not is_hover else (120, 120, 120)
                pygame.draw.rect(screen, bg, r, border_radius=6)
                # piece key uses the color of the pawn being promoted
                p = board.get_piece(fr)
                color = p.color if p else 'white'
                key = f"{color}_{choice}"
                img = scaled_sprites.get(key)
                if img:
                    screen.blit(img, (rx, y))
                else:
                    label = small_font.render(choice[0].upper(), True, (255,255,255))
                    screen.blit(label, (rx + w//2 - label.get_width()//2, y + h//2 - label.get_height()//2))
                if is_hover:
                    pygame.draw.rect(screen, (200, 200, 50), r, 3, border_radius=6)
                promotion_rects.append(r)

    # Main event loop
    while True:
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                pygame.quit()
                return
            elif event.type == pygame.KEYDOWN:
                if event.key == pygame.K_u:
                    if move_history:
                        _, undo = move_history.pop()
                        board.undo_move(undo)
                        last_move = None
                elif event.key == pygame.K_s:
                    out = os.path.join(os.path.dirname(__file__), '..', 'gui_snapshot.png')
                    pygame.image.save(screen, os.path.abspath(out))
                elif event.key == pygame.K_g:
                    # export PGN (basic headers + SAN move list)
                    header = []
                    from datetime import datetime
                    today = datetime.utcnow().strftime('%Y.%m.%d')
                    header.append('[Event "QuantumChess"]')
                    header.append('[Site "Local"]')
                    header.append(f'[Date "{today}"]')
                    header.append('[Round "1"]')
                    header.append('[White "Player"]')
                    header.append('[Black "Player"]')
                    header.append('[Result "*"]')
                    # build move text from SANs in move_history
                    sans = [txt for txt, _ in move_history]
                    parts = []
                    for i in range(0, len(sans), 2):
                        mn = i//2 + 1
                        w = sans[i]
                        b = sans[i+1] if i+1 < len(sans) else ''
                        if b:
                            parts.append(f"{mn}. {w} {b}")
                        else:
                            parts.append(f"{mn}. {w}")
                    moves_line = ' '.join(parts)
                    pgn = '\n'.join(header) + '\n\n' + moves_line + ' \n'
                    out = os.path.join(os.path.dirname(__file__), '..', 'game.pgn')
                    try:
                        with open(out, 'w', encoding='utf-8') as f:
                            f.write(pgn)
                    except Exception:
                        pass
                elif event.key == pygame.K_BACKSPACE:
                    if arrows:
                        arrows.pop()
                else:
                    # keyboard shortcuts for promotion selection when pending
                    if promotion_pending:
                        keymap = {
                            pygame.K_q: 'queen',
                            pygame.K_r: 'rook',
                            pygame.K_b: 'bishop',
                            pygame.K_n: 'knight',
                            pygame.K_1: 'queen',
                            pygame.K_2: 'rook',
                            pygame.K_3: 'bishop',
                            pygame.K_4: 'knight',
                            pygame.K_ESCAPE: None,
                        }
                        if event.key in keymap:
                            choice = keymap[event.key]
                            if choice is None:
                                promotion_pending = None
                                promotion_rects.clear()
                            else:
                                fr, to = promotion_pending
                                san = _move_to_san(fr, to, promotion=choice)
                                undo = board.make_move(fr, to, promotion=choice)
                                move_history.append((san, undo))
                                last_move = (fr, to)
                                promotion_pending = None
                                promotion_rects.clear()
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                mx, my = event.pos
                # promotion dialog click handling
                if promotion_pending:
                    for idx, r in enumerate(promotion_rects):
                        if r.collidepoint(mx, my):
                            promo = promotion_choices[idx]
                            fr, to = promotion_pending
                            san = _move_to_san(fr, to, promotion=promo)
                            undo = board.make_move(fr, to, promotion=promo)
                            move_history.append((san, undo))
                            last_move = (fr, to)
                            promotion_pending = None
                            promotion_rects.clear()
                            selected = None
                            legal_targets = set()
                            break
                    continue
                # ignore clicks in the panel area
                if mx >= board_px:
                    continue
                sq_size = board_px // 8
                fx = mx // sq_size
                fy = 7 - (my // sq_size)
                if 0 <= fx < 8 and 0 <= fy < 8:
                    sq = coords_to_square(fx, fy)
                    piece = board.get_piece(sq)
                    # start dragging if piece belongs to player to move
                    if piece and piece.color == board.turn:
                        dragging = True
                        drag_from = sq
                        selected = sq
                        legal_targets = {t for f, t in board.generate_all_legal_moves(board.turn) if f == selected}
                        sqx = fx * sq_size
                        sqy = (7 - fy) * sq_size
                        scaled = _get_scaled_sprites(sq_size)
                        key = f"{piece.color}_{piece.piece_type}"
                        drag_surf = scaled.get(key)
                        drag_offset = (mx - sqx, my - sqy)
                        drag_pos = (mx - drag_offset[0], my - drag_offset[1])
                    else:
                        # click-to-move fallback: if a source is selected, attempt move
                        if selected is None:
                            if piece and piece.color == board.turn:
                                selected = sq
                                legal_targets = {t for f, t in board.generate_all_legal_moves(board.turn) if f == selected}
                        else:
                            if (selected, sq) in board.generate_all_legal_moves(board.turn):
                                p = board.get_piece(selected)
                                fx2, fy2 = square_to_coords(sq)
                                if p and p.piece_type == 'pawn' and ((p.color == 'white' and fy2 == 7) or (p.color == 'black' and fy2 == 0)):
                                    promotion_pending = (selected, sq)
                                else:
                                    try:
                                        # compute SAN, then apply move and store undo
                                        san = _move_to_san(selected, sq)
                                        undo = board.make_move(selected, sq)
                                    except AssertionError:
                                        undo = None
                                    if undo:
                                        move_history.append((san, undo))
                                        last_move = (selected, sq)
                                        scaled = _get_scaled_sprites(sq_size)
                                        moving_key = f"{p.color}_{p.piece_type}"
                                        piece_surf = scaled.get(moving_key)
                                        animate_move(selected, sq, piece_surf, capture=(undo.get('captured_piece') is not None))
                            selected = None
                            legal_targets = set()

            elif event.type == pygame.MOUSEMOTION:
                if dragging:
                    mx, my = event.pos
                    drag_pos = (mx - drag_offset[0], my - drag_offset[1])
                if drawing_arrow:
                    arrow_current_pos = event.pos

            elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
                mx, my = event.pos
                if dragging and drag_from is not None:
                    sq_size = board_px // 8
                    if mx < board_px:
                        fx = mx // sq_size
                        fy = 7 - (my // sq_size)
                        if 0 <= fx < 8 and 0 <= fy < 8:
                            target = coords_to_square(fx, fy)
                            if (drag_from, target) in board.generate_all_legal_moves(board.turn):
                                p = board.get_piece(drag_from)
                                fx2, fy2 = square_to_coords(target)
                                mods = pygame.key.get_mods()
                                if mods & pygame.KMOD_SHIFT:
                                    premove = (drag_from, target, p.color if p else 'white')
                                else:
                                    if p and p.piece_type == 'pawn' and ((p.color == 'white' and fy2 == 7) or (p.color == 'black' and fy2 == 0)):
                                        promotion_pending = (drag_from, target)
                                    else:
                                            try:
                                                san = _move_to_san(drag_from, target)
                                                undo = board.make_move(drag_from, target)
                                            except AssertionError:
                                                undo = None
                                            if undo:
                                                move_history.append((san, undo))
                                                last_move = (drag_from, target)
                                                scaled = _get_scaled_sprites(sq_size)
                                                moving_key = f"{p.color}_{p.piece_type}"
                                                piece_surf = scaled.get(moving_key)
                                                animate_move(drag_from, target, piece_surf, capture=(undo.get('captured_piece') is not None))
                    # reset dragging state
                    dragging = False
                    drag_from = None
                    drag_surf = None
                    drag_offset = (0, 0)
                    drag_pos = (0, 0)
                    selected = None
                    legal_targets = set()
                    # after a move, attempt to auto-execute premove if present
                    if premove and last_move:
                        pf, pt, pcol = premove
                        if board.turn == pcol and (pf, pt) in board.generate_all_legal_moves(board.turn):
                            try:
                                san2 = _move_to_san(pf, pt, promotion='queen')
                                undo2 = board.make_move(pf, pt, promotion='queen')
                            except Exception:
                                undo2 = None
                            if undo2:
                                move_history.append((san2, undo2))
                                last_move = (pf, pt)
                            premove = None

            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 3:
                mx, my = event.pos
                if mx < board_px:
                    sq_size = board_px // 8
                    fx = mx // sq_size
                    fy = 7 - (my // sq_size)
                    if 0 <= fx < 8 and 0 <= fy < 8:
                        arrow_start = coords_to_square(fx, fy)
                        drawing_arrow = True

            elif event.type == pygame.MOUSEBUTTONUP and event.button == 3:
                mx, my = event.pos
                if drawing_arrow and arrow_start is not None and mx < board_px:
                    sq_size = board_px // 8
                    fx = mx // sq_size
                    fy = 7 - (my // sq_size)
                    if 0 <= fx < 8 and 0 <= fy < 8:
                        arrow_to = coords_to_square(fx, fy)
                        arrows.append({
                            'from': arrow_start,
                            'to': arrow_to,
                            'color': board.turn,
                            'style': 'solid',
                            'alpha': 200,
                            'ttl': 0,
                            'created': pygame.time.get_ticks(),
                        })
                else:
                    # right-click release without drag: treat as arrow removal if clicked on an existing arrow endpoint
                    if mx < board_px:
                        sq_size = board_px // 8
                        fx = mx // sq_size
                        fy = 7 - (my // sq_size)
                        if 0 <= fx < 8 and 0 <= fy < 8:
                            clicked_sq = coords_to_square(fx, fy)
                            # remove arrows that end or start on clicked square
                            arrows[:] = [a for a in arrows if not (a.get('from') == clicked_sq or a.get('to') == clicked_sq)]
                drawing_arrow = False
                arrow_start = None
                arrow_current_pos = (0, 0)

        # draw
        screen.fill((0, 0, 0))
        if dragging and drag_surf:
            draw_board(exclude_sq=drag_from, moving_surface=drag_surf, moving_pos=drag_pos)
        else:
            draw_board()
        draw_panel()
        pygame.display.flip()
        clock.tick(30)

    pygame.quit()

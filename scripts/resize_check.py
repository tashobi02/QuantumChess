#!/usr/bin/env python3
"""Manual check that pygame window resizing works smoothly on this system.

Run: python scripts/resize_check.py
"""

import pygame
import sys
import time

def main():
    pygame.init()
    
    # Create a simple resizable window
    screen = pygame.display.set_mode((800, 600), pygame.RESIZABLE | pygame.DOUBLEBUF)
    pygame.display.set_caption("Resize Test - Try resizing this window!")
    
    print("=" * 60)
    print("PYGAME SMOOTH RESIZE TEST")
    print("=" * 60)
    print(f"Pygame version: {pygame.version.ver}")
    print(f"SDL version: {pygame.version.SDL}")
    print(f"Initial window size: 800x600")
    print("\nINSTRUCTIONS:")
    print("  1. Try dragging the window corners/edges to resize")
    print("  2. Window updates 100ms after you stop dragging")
    print("  3. Press ESC or close window to exit")
    print("  4. Should be smooth without lag during active dragging!")
    print("=" * 60)
    print()
    
    clock = pygame.time.Clock()
    running = True
    resize_count = 0
    
    # Smooth resize state
    pending_resize = None
    last_resize_time = 0
    resize_delay = 0.1  # 100ms debounce for smooth performance
    
    while running:
        current_time = time.time()
        
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
            elif event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE:
                    running = False
            elif event.type == pygame.VIDEORESIZE:
                # Store for debounced processing (don't recreate surface immediately)
                pending_resize = (event.w, event.h)
                last_resize_time = current_time
        
        # Process debounced resize (update surface + log)
        if pending_resize and (current_time - last_resize_time) >= resize_delay:
            new_width, new_height = pending_resize
            screen = pygame.display.set_mode((new_width, new_height), pygame.RESIZABLE | pygame.DOUBLEBUF)
            resize_count += 1
            print(f"✓ RESIZE #{resize_count}: {new_width}x{new_height}")
            pending_resize = None
        
        # Draw simple background
        screen.fill((40, 40, 60))
        
        # Display current window size
        font = pygame.font.Font(None, 48)
        width, height = screen.get_size()
        text = font.render(f"{width} x {height}", True, (255, 255, 255))
        text_rect = text.get_rect(center=(width // 2, height // 2))
        screen.blit(text, text_rect)
        
        # Show instructions
        small_font = pygame.font.Font(None, 24)
        help_text = small_font.render("Drag edges to resize (no lag!) • ESC to exit", True, (200, 200, 200))
        help_rect = help_text.get_rect(center=(width // 2, height - 30))
        screen.blit(help_text, help_rect)
        
        # Show if resize is pending
        if pending_resize:
            pending_text = small_font.render("Resizing...", True, (255, 200, 100))
            pending_rect = pending_text.get_rect(center=(width // 2, 30))
            screen.blit(pending_text, pending_rect)
        
        pygame.display.flip()
        clock.tick(60)
    
    pygame.quit()
    
    print()
    print("=" * 60)
    if resize_count > 0:
        print(f"✓ SUCCESS: Processed {resize_count} UI update(s)")
        print("  Resize should have felt instant and smooth!")
    else:
        print("✗ NO UI UPDATES COMPLETED")
        print("  The window may not be resizable on this system")
    print("=" * 60)

if __name__ == "__main__":
    main()

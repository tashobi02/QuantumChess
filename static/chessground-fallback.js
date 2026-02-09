// Minimal Chessground fallback for offline/testing.
// Provides a tiny subset of the Chessground API used by the UI:
// - new Chessground(container, {fen, movable:{events:{after}}})
// - .set({fen}) updates the board
(function(window){
  if(window.Chessground) return; // don't override real lib

  const files = ['a','b','c','d','e','f','g','h'];
  const pieceMap = {
    'K':'\u2654','Q':'\u2655','R':'\u2656','B':'\u2657','N':'\u2658','P':'\u2659',
    'k':'\u265A','q':'\u265B','r':'\u265C','b':'\u265D','n':'\u265E','p':'\u265F'
  };

  function parseFen(fen){
    const parts = fen.split(' ');
    const placement = parts[0];
    const rows = placement.split('/');
    const state = {};
    for(let r=0;r<8;++r){
      const row = rows[r];
      let fileIndex = 0;
      for(const ch of row){
        if(/[1-8]/.test(ch)){
          fileIndex += parseInt(ch,10);
        } else {
          const rank = 8 - r;
          const sq = files[fileIndex] + rank;
          state[sq] = ch;
          fileIndex++;
        }
      }
    }
    return state;
  }

  function createBoard(container){
    container.classList.add('cg-board');
    container.innerHTML = '';
    const board = document.createElement('div');
    board.className = 'cg-board-inner';
    for(let r=8;r>=1;--r){
      for(let f=0; f<8; ++f){
        const sq = files[f] + r;
        const cell = document.createElement('div');
        // assign light/dark based on file+rank to produce a checkerboard
        const isLight = ((f + r) % 2) === 0;
        cell.className = 'cg-square ' + (isLight ? 'light' : 'dark');
        cell.dataset.square = sq;
        board.appendChild(cell);
      }
    }
    container.appendChild(board);
    return container;
  }

  function setPieces(container, state){
    const cells = container.querySelectorAll('.cg-square');
    cells.forEach(c => c.innerHTML = '');
    for(const sq in state){
      const ch = state[sq];
      if(!ch) continue;
      const cell = container.querySelector(`.cg-square[data-square="${sq}"]`);
      if(!cell) continue;
      const span = document.createElement('div');
      span.className = 'cg-piece';
      span.textContent = pieceMap[ch] || ch;
      span.style.cursor = 'grab';
      // store original fen char for color checks
      cell.dataset.pieceChar = ch;
      cell.appendChild(span);
    }
  }

  function Chessground(container, opts){
    if(!(this instanceof Chessground)) return new Chessground(container, opts);
    const self = this;
    this.container = container;
    this.events = (opts && opts.movable && opts.movable.events) ? opts.movable.events : {};
    // allowed color: 'white' | 'black' | 'both'
    this.allowedColor = (opts && opts.movable && opts.movable.color) ? opts.movable.color : 'both';
    createBoard(container);
    this.set = (opts) => {
      try{
        if(opts && opts.fen){
          const state = parseFen(opts.fen);
          setPieces(container, state);
        }
        if(opts && opts.movable && typeof opts.movable.color === 'string'){
          self.allowedColor = opts.movable.color;
        }
      } catch(e){ console.warn('fallback set', e); }
    };

    // basic drag handling
    let dragging = null;
    let originSq = null;
    container.addEventListener('pointerdown', function(ev){
      const piece = ev.target.closest('.cg-piece');
      const cell = ev.target.closest('.cg-square');
      if(!piece || !cell) return;
      // enforce allowed color using closure 'self'
      const pieceChar = cell.dataset.pieceChar;
      const pieceIsWhite = pieceChar && /[A-Z]/.test(pieceChar);
      if(self.allowedColor === 'white' && !pieceIsWhite) return;
      if(self.allowedColor === 'black' && pieceIsWhite) return;
      originSq = cell.dataset.square;
      dragging = piece.cloneNode(true);
      dragging.style.position = 'fixed';
      dragging.style.pointerEvents = 'none';
      dragging.style.opacity = '0.9';
      document.body.appendChild(dragging);
      const move = (e)=>{
        dragging.style.left = (e.clientX - 16)+'px';
        dragging.style.top = (e.clientY - 16)+'px';
      };
      const up = (e)=>{
        document.removeEventListener('pointermove', move);
        document.removeEventListener('pointerup', up);
        const el = document.elementFromPoint(e.clientX, e.clientY);
        const destCell = el ? el.closest('.cg-square') : null;
        const destSq = destCell ? destCell.dataset.square : null;
        if(dragging && dragging.parentNode) dragging.parentNode.removeChild(dragging);
        dragging = null;
        if(destSq && originSq && destSq !== originSq){
          if(typeof Chessground._after === 'function') Chessground._after(originSq, destSq);
          if(self.events && self.events.after) self.events.after(originSq, destSq);
        }
      };
      document.addEventListener('pointermove', move);
      document.addEventListener('pointerup', up);
    });

    // store last fen
    if(opts && opts.fen) this.set({fen: opts.fen});
    return this;
  }

  // expose a global hook for tests
  Chessground._after = null;
  window.Chessground = Chessground;
})(window);

(function(){
  const statusEl = document.getElementById('status');
  const files = ['a','b','c','d','e','f','g','h'];
  let cg = null;

  function pieceTypeToChar(type, color){
    const map = { pawn:'p', knight:'n', bishop:'b', rook:'r', queen:'q', king:'k' };
    const ch = map[type] || 'p';
    return color === 'white' ? ch.toUpperCase() : ch;
  }

  function boardStateToFen(state){
    const rows = [];
    for(let r=8;r>=1;--r){
      let row = '';
      let empty = 0;
      for(let f=0; f<8; ++f){
        const sq = files[f] + r;
        const p = state.board[sq];
        if(!p){ empty++; continue; }
        if(empty>0){ row += empty; empty = 0; }
        row += pieceTypeToChar(p.piece_type, p.color);
      }
      if(empty>0) row += empty;
      rows.push(row);
    }
    const placement = rows.join('/');
    const turn = (state.turn === 'white') ? 'w' : 'b';
    const castling = '-';
    const ep = state.en_passant || '-';
    const half = state.halfmove_clock || 0;
    const full = state.fullmove_number || 1;
    return `${placement} ${turn} ${castling} ${ep} ${half} ${full}`;
  }

  async function fetchState(){
    const res = await fetch('/state');
    if(!res.ok) throw new Error('failed to load state');
    const j = await res.json();
    return j.state;
  }

  function setStatus(msg){ statusEl.textContent = msg; }

  async function renderOnce(){
    try{
      setStatus('Loading board...');
      const state = await fetchState();
      const fen = boardStateToFen(state);
      setStatus('Board loaded — turn: ' + state.turn);
      if(!cg){
        cg = Chessground(document.getElementById('board'), {
          fen: fen,
          coordinates: true,
          viewOnly: false,
          movable: {
            free: true,
            // allow moving only pieces of the side whose turn it is
            color: state.turn,
            showDests: true,
            events: {
              after: onAfter
            }
          }
        });
      } else {
        try{
          cg.set({ fen: fen });
          // update allowed color on live board
          try{ cg.set({ movable: { color: state.turn } }); } catch(e){}
        } catch(e){
          // fall back to re-init if API differs
          document.getElementById('board').innerHTML = '';
          cg = Chessground(document.getElementById('board'), { fen: fen, movable: { color: state.turn } });
        }
      }

      // apply quantum visuals (ghosting) if backend provides piece ids repeated across squares
      applyQuantumVisuals(state);
    } catch(err){
      console.error(err);
      setStatus('Error loading board');
    }
  }

  async function onAfter(orig, dest){
    setStatus(`Sending move ${orig}->${dest}...`);
    try{
      const res = await fetch('/move', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ from: orig, to: dest })
      });
      const j = await res.json();
      if(!res.ok){
        console.error('move error', j);
        setStatus('Move rejected by server');
        // reload authoritative state
        await renderOnce();
        return;
      }
      const state = j.state;
      const fen = boardStateToFen(state);
      try{
        cg.set({ fen: fen });
        try{ cg.set({ movable: { color: state.turn } }); } catch(e){}
      } catch(e){
        // re-init if set isn't supported
        document.getElementById('board').innerHTML = '';
        cg = Chessground(document.getElementById('board'), { fen: fen, movable: { color: state.turn } });
      }
      // update quantum visuals after move
      applyQuantumVisuals(state);
      setStatus('Move applied — turn: ' + state.turn);
    } catch(err){
      console.error(err);
      setStatus('Network error');
      await renderOnce();
    }
  }

  // mark squares whose pieces share the same `id` across multiple squares
  function applyQuantumVisuals(state){
    try{
      // clear previous marks
      const boardEl = document.getElementById('board');
      const prev = boardEl.querySelectorAll('.qc-ghost');
      prev.forEach(n => n.classList.remove('qc-ghost'));

      // build id -> [squares]
      const ids = {};
      for(const sq in state.board){
        const p = state.board[sq];
        if(!p) continue;
        const pid = p.id || (p.piece_type + '@' + p.color + '@' + sq);
        if(!ids[pid]) ids[pid] = [];
        ids[pid].push(sq);
      }

      // for any id with multiple locations, mark each square element as ghost
      Object.values(ids).forEach(list => {
        if(list.length <= 1) return;
        list.forEach(sq => {
          const sel = `.cg-board .cg-square[data-square="${sq}"]`;
          const el = document.querySelector(sel);
          if(el) el.classList.add('qc-ghost');
        });
      });
    } catch(e){
      // non-fatal: visualization best-effort
      console.warn('quantum visuals failed', e);
    }
  }

  // initial render
  renderOnce();

  // reset button
  const resetBtn = document.getElementById('qc-reset');
  if(resetBtn){
    resetBtn.addEventListener('click', async ()=>{
      setStatus('Resetting board...');
      try{
        await fetch('/reset', { method: 'POST' });
        await renderOnce();
        setStatus('Board reset');
      } catch(e){
        console.error(e);
        setStatus('Reset failed');
      }
    });
  }

  // refresh button (force refetch without resetting server)
  const refreshBtn = document.getElementById('qc-refresh');
  if(refreshBtn){
    refreshBtn.addEventListener('click', async ()=>{
      setStatus('Refreshing board...');
      try{
        await renderOnce();
        setStatus('Board refreshed');
      } catch(e){
        console.error(e);
        setStatus('Refresh failed');
      }
    });
  }

  // expose reload for debugging
  window.qc_reload = renderOnce;
})();

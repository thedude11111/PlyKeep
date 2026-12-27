/* Local, single-worker UCI transport. The caller owns chess legality and game policy. */
(() => {
  'use strict';
  const MOVE = /^[a-h][1-8][a-h][1-8][qrbn]?$/;
  function validFen(fen) {
    if (typeof fen !== 'string' || fen.length > 100) return false;
    const fields = fen.split(' ');
    if (fields.length !== 6) return false;
    const ranks = fields[0].split('/');
    return ranks.length === 8 && ranks.every(rank => /^[prnbqkPRNBQK1-8]+$/.test(rank) && !/[1-8]{2}/.test(rank) &&
      [...rank].reduce((sum, cell) => sum + (/[1-8]/.test(cell) ? Number(cell) : 1), 0) === 8) &&
      /^(w|b)$/.test(fields[1]) && /^(?:-|K?Q?k?q?)$/.test(fields[2]) && fields[2] !== '' &&
      /^(?:-|[a-h][36])$/.test(fields[3]) && /^\d{1,6}$/.test(fields[4]) && /^[1-9]\d{0,5}$/.test(fields[5]);
  }
  function exactInfo(line) {
    return /^info depth \d+\b/.test(line) &&
      /\bscore (?:cp|mate) -?\d+(?= |$)/.test(line) &&
      !/\b(?:lowerbound|upperbound)\b/.test(line) &&
      /\bwdl \d+ \d+ \d+(?= |$)/.test(line) &&
      /\bpv(?: [a-h][1-8][a-h][1-8][qrbn]?)+$/.test(line);
  }
  class OfflineEngine {
    constructor() {
      this.worker = null;
      this.pending = null;
      this.state = 'new';
      this.last = null;
      this.startPromise = null;
    }
    start() {
      if (this.state === 'closed') return Promise.reject(new Error('Engine is closed'));
      if (this.startPromise) return this.startPromise;
      this.state = 'uci';
      this.startPromise = new Promise((resolve, reject) => {
        this.pending = {resolve, reject, timer: setTimeout(() => this.fail('Engine startup timed out'), 30000)};
        try {
          this.worker = new Worker('stockfish/stockfish-19-lite-single.js');
          this.worker.onmessage = event => {
            if (typeof event.data !== 'string') return;
            for (const line of event.data.split(/\r?\n/)) this.line(line);
          };
          this.worker.onerror = event => {
            event.preventDefault();
            this.fail('Local engine failed to load or crashed');
          };
          this.worker.onmessageerror = () => this.fail('Local engine returned unreadable data');
          this.worker.postMessage('uci');
        } catch (_) { this.fail('Local engine could not start'); }
      });
      return this.startPromise;
    }
    line(line) {
      if (this.state === 'uci' && line === 'uciok') {
        this.state = 'starting';
        for (const command of ['ucinewgame', 'setoption name UCI_ShowWDL value true', 'setoption name Hash value 16', 'isready']) this.worker.postMessage(command);
      } else if (this.state === 'starting' && line === 'readyok') {
        this.state = 'ready';
        this.finish();
      } else if (this.state === 'searching') {
        if (exactInfo(line)) this.last = line;
        if (/^bestmove\b/.test(line)) {
          if (!this.last) return this.fail('Engine finished without an exact evaluation');
          this.state = 'ready';
          this.finish(this.last);
        }
      }
    }
    search(startFen, moves) {
      if (!validFen(startFen) || !Array.isArray(moves) || moves.length > 10000 ||
          !Array.from(moves).every(move => typeof move === 'string' && MOVE.test(move))) {
        return Promise.reject(new Error('Invalid engine position or moves'));
      }
      if (this.state !== 'ready') return Promise.reject(new Error('Engine is not ready'));
      this.state = 'searching';
      this.last = null;
      return new Promise((resolve, reject) => {
        this.pending = {resolve, reject, timer: setTimeout(() => this.fail('Engine search timed out'), 30000)};
        try {
          this.worker.postMessage('position fen ' + startFen + (moves.length ? ' moves ' + moves.join(' ') : ''));
          this.worker.postMessage('go nodes 15000');
        } catch (_) { this.fail('Engine search could not start'); }
      });
    }
    finish(value) {
      const pending = this.pending;
      this.pending = null;
      if (pending) { clearTimeout(pending.timer); pending.resolve(value); }
    }
    fail(message) { this.close(message); }
    close(message = 'Engine closed') {
      this.state = 'closed';
      const worker = this.worker;
      this.worker = null;
      if (worker) {
        worker.onmessage = worker.onerror = worker.onmessageerror = null;
        worker.terminate();
      }
      const pending = this.pending;
      this.pending = null;
      this.last = null;
      if (pending) { clearTimeout(pending.timer); pending.reject(new Error(message)); }
    }
  }
  window.OfflineEngine = OfflineEngine;
})();

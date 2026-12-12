// Which of a tool's requests may still act: an answer that arrives after a newer request, Esc or the tool's end is dropped.

/** A generation count for one tool's requests: next() before asking, current(token) before acting on the answer, drop() in the
    tool's clear() so nothing asked before acts afterwards (a kerb end answered after Esc adds no kerb). */
export class Latest {
  private n = 0;

  constructor(private progress?: (message: string | null) => void) {}

  next() { this.progress?.(null); return ++this.n; }

  /** Keep this request's progress until it finishes or a later pick dismisses it. */
  async track<T>(token: number, message: string, work: Promise<T>) {
    if (this.current(token)) this.progress?.(message);
    try { return await work; }
    finally { if (this.current(token)) this.progress?.(null); }
  }

  current(token: number) { return token === this.n; }

  drop() { this.next(); }
}

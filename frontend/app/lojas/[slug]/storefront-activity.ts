/** Explicit storefront events. The visit and pending activity live only in memory. */

type ProductAction = "product_open" | "whatsapp_product";
type Event = {
  kind: "presence" | "search_used" | "search_cleared";
} | {
  kind: "sort_changed"; sort: string;
} | {
  kind: "filter_applied"; ref: string;
} | {
  kind: "filter_cleared"; field: string;
} | {
  kind: ProductAction; ref: string; position?: number; since_filter_ms?: number;
} | {
  kind: "product_initial_view" | "product_scroll_pause" | "product_detail_time";
  ref: string; duration_ms: number;
} | {
  kind: "cart_add" | "cart_remove" | "cart_quantity";
  ref: string; source: "catalog" | "detail" | "drawer"; previous: number; quantity: number;
} | {
  kind: "whatsapp_cart_drawer" | "whatsapp_cart_summary"; lines: number;
};

export type CartSource = Extract<Event, { kind: "cart_add" | "cart_remove" | "cart_quantity" }>["source"];
type Queued = Event & { seq: number; elapsed_ms: number; active_ms: number };
type Selection = { filters: Record<string, string | string[]>; sort: string; search: boolean };
const VISIT_LIMIT = 2 * 60 * 60 * 1000;
const MIN_BATCH = 8;
const BATCH_SIZE = 12;
const EVENT_LIMIT = 116;
const BATCH_LIMIT = 40;
const CHECKPOINT_MS = 4 * 60_000;

export function browserOptOut() {
  const privacy = navigator as Navigator & { globalPrivacyControl?: boolean };
  return privacy.globalPrivacyControl === true || privacy.doNotTrack === "1";
}

export class StorefrontActivity {
  private readonly visit = crypto.randomUUID();
  private readonly endpoint: string;
  private readonly started = performance.now();
  private token = "";
  private queue: Queued[] = [];
  private seq = 0;
  private batches = 0;
  private attempts = 0;
  private sending = false;
  private stopped = false;
  private revoked = false;
  private finalSeq = 0;
  private foreground = 0;
  private shownAt: number | undefined = document.hidden ? undefined : this.started;
  private checkpointAt = -1000;
  private filterAt: number | undefined;
  private selection: Selection;
  private detail?: { ref: string; since: number };
  private readonly interval: number;
  private readonly visibility: CardVisibility;

  constructor(slug: string, baseline: Selection) {
    this.selection = baseline;
    this.endpoint = `/api/v1/public/stores/${encodeURIComponent(slug)}/analytics`;
    this.visibility = new CardVisibility((kind, ref, duration_ms) => this.event({ kind, ref, duration_ms }));
    document.addEventListener("visibilitychange", this.onVisibility);
    window.addEventListener("pagehide", this.onExit);
    this.interval = window.setInterval(this.tick, 5_000);
    this.event({ kind: "presence" });
    void this.start();
  }

  private send(body: object, keepalive = false) {
    return fetch(this.endpoint, {
      method: "POST", credentials: "omit", referrerPolicy: "no-referrer",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body), keepalive,
      signal: keepalive ? undefined : AbortSignal.timeout(4_000),
    });
  }

  private async start() {
    if (this.stopped || this.sending || this.attempts >= 3) return;
    this.sending = true;
    this.attempts += 1;
    try {
      const response = await this.send({ operation: "start", visit: this.visit, consent: "storefront-v1" });
      if (!response.ok) {
        if (response.status < 500 && response.status !== 429) this.stop();
        return;
      }
      const { token } = await response.json();
      if (typeof token !== "string") return;
      this.token = token;
      if (this.revoked) this.sendRevocation();
    } catch {
      // Shopping continues when the optional endpoint is unavailable.
    } finally {
      this.sending = false;
      if (this.token && !this.stopped) void this.flush(document.hidden);
    }
  }

  private active(at = performance.now()) {
    return this.foreground + (this.shownAt === undefined ? 0 : at - this.shownAt);
  }

  event(event: Event) {
    if (this.stopped || this.seq >= EVENT_LIMIT || this.queue.length >= 36) return;
    const at = performance.now();
    if (at - this.started > VISIT_LIMIT) return;
    const elapsed_ms = Math.round(at - this.started);
    const active_ms = Math.min(elapsed_ms, Math.round(this.active(at)));
    this.queue.push({ ...event, seq: ++this.seq, elapsed_ms, active_ms });
    if (this.queue.length >= MIN_BATCH) void this.flush();
  }

  applied(next: Selection, proof: (field: string, value: string) => string | undefined) {
    if (this.stopped) return;
    let changed = false;
    for (const field of new Set([...Object.keys(this.selection.filters), ...Object.keys(next.filters)])) {
      const values = [next.filters[field] ?? []].flat();
      const previous = [this.selection.filters[field] ?? []].flat();
      if (values.length === previous.length && values.every((value) => previous.includes(value))) continue;
      if (previous.some((value) => !values.includes(value))) this.event({ kind: "filter_cleared", field });
      for (const value of values) {
        if (!previous.includes(value)) {
          const ref = proof(field, value);
          if (ref) this.event({ kind: "filter_applied", ref });
        }
      }
      changed = true;
    }
    if (next.sort !== this.selection.sort) {
      this.event({ kind: "sort_changed", sort: next.sort || "default" });
      changed = true;
    }
    if (next.search !== this.selection.search) {
      this.event({ kind: next.search ? "search_used" : "search_cleared" });
      changed = true;
    }
    this.selection = next;
    if (changed) this.filterAt = this.active();
  }

  product(kind: ProductAction, ref: string | undefined, position: number) {
    if (!ref || this.stopped) return;
    this.event({
      kind, ref, position: position <= 10_000 ? position : undefined,
      since_filter_ms: this.filterAt === undefined ? undefined : Math.round(this.active() - this.filterAt),
    });
    if (kind === "whatsapp_product") void this.flush(true);
  }

  showDetail(open: boolean, ref: string | undefined, position: number) {
    if (!ref || this.stopped) return;
    if (open) {
      if (this.detail?.ref === ref) return;
      this.closeDetail();
      this.product("product_open", ref, position);
      this.detail = { ref, since: this.active() };
      this.visibility.overlay(true);
    } else if (this.detail?.ref === ref) {
      this.closeDetail();
      this.visibility.overlay(false);
    }
  }

  private closeDetail() {
    if (!this.detail) return;
    const { ref, since } = this.detail;
    this.detail = undefined;
    const duration_ms = Math.round(this.active() - since);
    if (duration_ms >= 250) this.event({ kind: "product_detail_time", ref, duration_ms });
  }

  cart(ref: string | undefined, previous: number, quantity: number, source: CartSource) {
    if (!ref || previous === quantity || Math.max(previous, quantity) > 9999) return;
    this.event({ kind: !previous ? "cart_add" : !quantity ? "cart_remove" : "cart_quantity", ref, previous, quantity, source });
  }

  whatsapp(source: "summary" | "drawer", lines: number) {
    if (lines > 0 && lines <= 500) {
      this.event({ kind: source === "summary" ? "whatsapp_cart_summary" : "whatsapp_cart_drawer", lines });
      void this.flush(true);
    }
  }

  cards(grid: HTMLElement | null, replacing: boolean, queryChanged: boolean) {
    this.visibility.cards(grid, replacing, queryChanged);
  }

  drawer(open: boolean) {
    this.visibility.overlay(open || Boolean(this.detail));
  }

  private checkpoint() {
    const active = this.active();
    if (active - this.checkpointAt < 1_000) return;
    this.checkpointAt = active;
    this.event({ kind: "presence" });
  }

  private tick = () => {
    if (performance.now() - this.started >= VISIT_LIMIT || (!this.token && this.attempts >= 3)) {
      this.stop();
      return;
    }
    if (document.hidden) return;
    if (this.active() - this.checkpointAt >= CHECKPOINT_MS) this.checkpoint();
    if (this.token) void this.flush();
    else void this.start();
  };

  private onVisibility = () => {
    const now = performance.now();
    this.visibility.visibility();
    if (document.hidden) {
      this.foreground = this.active(now);
      this.shownAt = undefined;
      this.checkpoint();
      void this.flush(true);
    } else {
      this.shownAt = now;
    }
  };

  private onExit = (event: PageTransitionEvent) => {
    if (!event.persisted) this.closeDetail();
    this.checkpoint();
    void this.flush(true);
  };

  private async flush(final = false) {
    if (this.stopped || !this.token || this.batches >= BATCH_LIMIT || !this.queue.length) return;
    if (final) {
      if (this.queue.at(-1)!.seq === this.finalSeq) return;
      const events = this.queue.length > BATCH_SIZE
        ? [...this.queue.slice(0, 1), ...this.queue.slice(-(BATCH_SIZE - 1))] : this.queue;
      this.finalSeq = events.at(-1)!.seq;
      this.batches += 1;
      this.keepalive({ operation: "events", visit: this.visit, token: this.token, events });
      return;
    }
    if (this.sending) return;
    this.sending = true;
    const events = this.queue.slice(0, BATCH_SIZE);
    this.batches += 1;
    try {
      const response = await this.send({ operation: "events", visit: this.visit, token: this.token, events });
      if (response.ok || response.status === 422) {
        this.queue = this.queue.filter(({ seq }) => seq > events.at(-1)!.seq);
      } else if (response.status !== 429 && response.status < 500) {
        this.stop();
      }
    } catch {
      // Retry the same sequence numbers at the next foreground tick.
    } finally {
      this.sending = false;
    }
  }

  private keepalive(body: object) {
    try {
      const data = new Blob([JSON.stringify(body)], { type: "application/json" });
      if (navigator.sendBeacon?.(this.endpoint, data)) return;
    } catch {
      // Some browsers block beacons; keepalive is also best effort.
    }
    void this.send(body, true).catch(() => undefined);
  }

  private sendRevocation() {
    if (this.token) this.keepalive({ operation: "revoke", visit: this.visit, token: this.token });
  }

  stop(revoke = false) {
    if (revoke && !this.revoked) {
      this.revoked = true;
      this.sendRevocation();
    }
    if (this.stopped) return;
    this.stopped = true;
    this.queue = [];
    window.clearInterval(this.interval);
    document.removeEventListener("visibilitychange", this.onVisibility);
    window.removeEventListener("pagehide", this.onExit);
    this.visibility.stop();
  }
}

const DWELL_MS = 1_500;
const SETTLED_MS = 250;

class CardVisibility {
  private readonly observer?: IntersectionObserver;
  private observed = new Set<Element>();
  private nearby = new Set<Element>();
  private qualified = new Map<Element, number>();
  private emitted = new Set<string>();
  private timer: number | undefined;
  private lastScroll = 0;
  private origin = window.scrollY;
  private scrolled = false;
  private covered = false;
  private replacing = false;
  private sinceScroll = 0;

  constructor(private readonly record: (kind: "product_initial_view" | "product_scroll_pause", ref: string, ms: number) => void) {
    if (typeof IntersectionObserver === "undefined") return;
    this.observer = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        if (!this.observed.has(entry.target)) continue;
        if (entry.isIntersecting) this.nearby.add(entry.target);
        else {
          this.nearby.delete(entry.target);
          this.qualified.delete(entry.target);
        }
      }
      this.schedule();
    }, { threshold: [0, 0.5, 1] });
    window.addEventListener("scroll", this.scroll, { passive: true });
    window.addEventListener("resize", this.resize, { passive: true });
  }

  cards(grid: HTMLElement | null, replacing: boolean, queryChanged: boolean) {
    if (!this.observer) return;
    this.replacing = replacing;
    if (queryChanged) {
      this.reset();
      this.origin = window.scrollY;
      this.scrolled = false;
      this.sinceScroll = 0;
    }
    const next = new Set(grid?.querySelectorAll("[data-analytics-card]"));
    for (const node of this.observed) {
      if (next.has(node)) continue;
      this.observer.unobserve(node);
      this.nearby.delete(node);
      this.qualified.delete(node);
    }
    for (const node of next) if (!this.observed.has(node)) this.observer.observe(node);
    this.observed = next;
    this.schedule();
  }

  overlay(covered: boolean) {
    if (this.covered === covered) return;
    this.covered = covered;
    this.visibility();
  }

  visibility() {
    this.reset();
    this.schedule();
  }

  private reset() {
    window.clearTimeout(this.timer);
    this.timer = undefined;
    this.qualified.clear();
  }

  private resize = () => this.visibility();

  private scroll = () => {
    if (this.replacing || this.covered) return;
    const now = performance.now();
    if (now - this.lastScroll >= SETTLED_MS) this.sinceScroll = 0;
    this.lastScroll = now;
    this.scrolled ||= Math.abs(window.scrollY - this.origin) >= 24;
    this.qualified.clear();
    this.schedule();
  };

  private schedule(delay = 0) {
    if (!this.observer || this.timer !== undefined || !this.nearby.size || document.hidden ||
        this.covered || this.replacing || this.emitted.size >= 36) return;
    this.timer = window.setTimeout(this.measure, delay);
  }

  private measure = () => {
    this.timer = undefined;
    if (document.hidden || this.covered || this.replacing || this.emitted.size >= 36) return;
    const now = performance.now();
    const wait = SETTLED_MS - (now - this.lastScroll);
    if (wait > 0) {
      this.schedule(wait);
      return;
    }
    const scrolling = this.scrolled;
    const kind = scrolling ? "product_scroll_pause" : "product_initial_view";
    let next = Infinity;
    for (const element of this.nearby) {
      if (!(element instanceof HTMLElement) || !element.isConnected) continue;
      const ref = element.dataset.analyticsRef;
      const key = `${kind}:${element.dataset.analyticsCard}`;
      if (!ref || this.emitted.has(key)) continue;
      const rect = element.getBoundingClientRect();
      const width = Math.max(0, Math.min(window.innerWidth, rect.right) - Math.max(0, rect.left));
      const height = Math.max(0, Math.min(window.innerHeight, rect.bottom) - Math.max(0, rect.top));
      const area = Math.min(rect.width, window.innerWidth) * Math.min(rect.height, window.innerHeight);
      if (!area || width * height < area / 2) {
        this.qualified.delete(element);
        continue;
      }
      const since = this.qualified.get(element) ?? now;
      this.qualified.set(element, since);
      if (now - since < DWELL_MS) {
        next = Math.min(next, DWELL_MS - (now - since));
        continue;
      }
      if (this.sinceScroll >= 4 || this.emitted.size >= 36) break;
      this.emitted.add(key);
      this.sinceScroll += 1;
      this.record(kind, ref, Math.round(now - since));
    }
    if (Number.isFinite(next) && this.sinceScroll < 4) this.schedule(next);
  };

  stop() {
    this.reset();
    this.observer?.disconnect();
    window.removeEventListener("scroll", this.scroll);
    window.removeEventListener("resize", this.resize);
    this.observed.clear();
    this.nearby.clear();
  }
}

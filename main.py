"""Deterministic pump.fun paper-replay bot (agent-fun/replay/v2).

Strategy: "confirmed survivor pyramid".
- Watch young bonding curves; enter only after the coin has survived its
  first slots with broad, buy-led flow and a confirmed price rise, so the
  1%-of-reserve size cap already allows a meaningful ticket.
- Pyramid into winners: add only while the position is in profit and the
  curve keeps making new highs, sizing each add at the reserve cap.
- Exit fast: hard stop, trailing stop after a real gain, sell-pressure
  exit, and a time stop for positions that go nowhere.
- Pace entries so at least 20 distinct mints get traded (the qualifying
  guardrail), relaxing the entry bar with small qualifier tickets when
  the distinct-mint count lags, and shrink/stop new risk if equity
  drawdown approaches the 50% guardrail.

No network, no clock, no randomness: decisions are a pure function of
the hello/batch messages on stdin. Replies go to stdout, one JSON line
per batch.
"""

import json
import sys

LAMPORTS = 1_000_000_000

# --- tunables (lamports / slots / ratios) ---
MIN_RESERVE = 3 * LAMPORTS          # real quote reserve floor to enter
MAX_RESERVE = 70 * LAMPORTS         # beyond this the curve is late-stage
MIN_AGE_SLOTS = 15                  # survive the creation-slot chaos
MAX_AGE_SLOTS = 6000                # ~40 min: still young
MIN_RISE = 1.35                     # price vs create price
MAX_RISE = 9.0                      # not already vertical
MIN_BUYERS = 6                      # distinct buyers seen
MIN_BUY_SHARE = 0.62                # buy SOL / total SOL in recent flow
FIRST_TICKET = 350_000_000          # 0.35 SOL max first buy
ADD_TICKET = 500_000_000            # 0.50 SOL max pyramid add
MAX_COST_PER_MINT = 1_400_000_000   # 1.4 SOL total cost cap per coin
MIN_TICKET = 20_000_000             # 0.02 SOL smallest useful buy
QUALIFIER_TICKET = 30_000_000       # small ticket to reach distinct-mint pace
STOP_LOSS = 0.82                    # exit at -18% vs cost
TRAIL_ARM = 1.45                    # trailing stop arms at +45%
TRAIL_GIVEBACK = 0.78               # exit if value falls to 78% of peak
TAKE_PROFIT = 3.2                   # bank it at +220%
TIME_STOP_SLOTS = 4500              # ~30 min without progress -> exit
ADD_COOLDOWN_SLOTS = 120
SELL_PRESSURE_SHARE = 0.72          # recent flow mostly sells -> exit
SLIPPAGE_BPS = 2500                 # fills land 2 slots later; stay fillable
FEE_BPS_EST = 125                   # protocol+creator fee estimate


class Coin:
    __slots__ = ("mint", "created_slot", "creator", "vt", "vq", "rt", "rq",
                 "create_price", "peak_price", "buyers", "flow", "trades",
                 "complete", "last_add_slot", "entered_slot", "peak_value",
                 "adds")

    def __init__(self, mint, slot):
        self.mint = mint
        self.created_slot = slot
        self.creator = None
        self.vt = 0
        self.vq = 0
        self.rt = 0
        self.rq = 0
        self.create_price = None
        self.peak_price = 0.0
        self.buyers = set()
        self.flow = []          # (slot, signed sol_lamports) recent trades
        self.trades = 0
        self.complete = False
        self.last_add_slot = -10 ** 9
        self.entered_slot = None
        self.peak_value = 0
        self.adds = 0

    def price(self):
        return self.vq / self.vt if self.vt > 0 else 0.0

    def sell_value(self, tokens):
        """Estimated lamports received selling `tokens` into the curve."""
        if tokens <= 0 or self.vt <= 0 or self.vq <= 0:
            return 0
        gross = self.vq * tokens // (self.vt + tokens)
        return gross * (10_000 - FEE_BPS_EST) // 10_000

    def recent_buy_share(self, slot, window=600):
        buy = sell = 0
        for s, amt in self.flow:
            if slot - s <= window:
                if amt > 0:
                    buy += amt
                else:
                    sell -= amt
        total = buy + sell
        return (buy / total) if total > 0 else 0.5, total


class Bot:
    def __init__(self, hello):
        self.hello = hello
        self.capital = int(hello["capital"]["lamports"])
        caps = hello.get("caps", {})
        self.max_positions = int(caps.get("max_open_positions", 5))
        self.max_orders = int(caps.get("max_orders_per_batch", 16))
        self.cap_bps = int(caps.get("max_order_bps_of_real_reserve", 100))
        fees = hello.get("fees", {})
        self.tx_fee = int(fees.get("base_fee_lamports", 5000)) + int(
            fees.get("priority_fee_lamports", 100000))
        self.cash = self.capital
        self.positions = {}     # mint -> (tokens, cost)
        self.pending = {}       # client_id -> order
        self.coins = {}
        self.active = {}        # mint -> last trade slot (entry candidates)
        self.traded_mints = set()
        self.next_id = 1
        self.first_slot = None
        self.peak_equity = self.capital

    # ---------- state folding ----------
    def coin(self, mint, slot):
        c = self.coins.get(mint)
        if c is None:
            c = Coin(mint, slot)
            self.coins[mint] = c
        return c

    def apply(self, batch):
        slot = batch["slot"]
        if self.first_slot is None:
            self.first_slot = slot
        for f in batch.get("fills", []):
            self.pending.pop(f.get("client_id"), None)
        account = batch.get("account", {})
        self.cash = int(account.get("cash_lamports", self.cash))
        self.positions = {}
        for p in account.get("positions", []):
            tokens = int(p["token_amount"])
            if tokens > 0:
                self.positions[p["mint"]] = (tokens, int(p["cost_lamports"]))
        for m in batch.get("marks", []):
            c = self.coin(m["mint"], m.get("slot", slot))
            c.vt = int(m["virtual_token_reserves"])
            c.vq = int(m["virtual_quote_reserves"])
            c.rt = int(m["real_token_reserves"])
            c.rq = int(m["real_quote_reserves"])
        for e in batch.get("events", []):
            kind = e.get("event")
            mint = e.get("mint")
            if not mint:
                continue
            eslot = int(e.get("slot", slot))
            c = self.coin(mint, eslot)
            if kind == "CreateEvent":
                c.created_slot = eslot
                c.creator = e.get("creator")
                c.vt = int(e["virtual_token_reserves"])
                c.vq = int(e["virtual_quote_reserves"])
                c.rt = int(e["real_token_reserves"])
                c.rq = int(e.get("real_quote_reserves", 0))
                if c.create_price is None and c.vt > 0:
                    c.create_price = c.price()
            elif kind == "TradeEvent":
                c.vt = int(e["virtual_token_reserves"])
                c.vq = int(e["virtual_quote_reserves"])
                c.rt = int(e["real_token_reserves"])
                c.rq = int(e["real_quote_reserves"])
                c.trades += 1
                sol = int(e.get("sol_amount", 0))
                if e.get("is_buy"):
                    c.flow.append((eslot, sol))
                    user = e.get("user")
                    if user and user != c.creator:
                        c.buyers.add(user)
                else:
                    c.flow.append((eslot, -sol))
                if len(c.flow) > 400:
                    c.flow = c.flow[-400:]
                self.active[mint] = eslot
                if c.create_price is None and c.vt > 0:
                    c.create_price = c.price()
            else:  # CompleteEvent or anything else terminal
                c.complete = True
            p = c.price()
            if p > c.peak_price:
                c.peak_price = p

    # ---------- helpers ----------
    def free_cash(self):
        free = self.cash
        for o in self.pending.values():
            free -= self.tx_fee
            if o["side"] == "buy":
                free -= int(o["quote_lamports"])
        return free

    def committed(self):
        mints = set(self.positions)
        for o in self.pending.values():
            if o["side"] == "buy":
                mints.add(o["mint"])
        return mints

    def equity(self):
        total = self.cash
        for mint, (tokens, _cost) in self.positions.items():
            c = self.coins.get(mint)
            if c is not None:
                total += c.sell_value(tokens)
        return total

    def size_cap(self, c):
        if c.complete:
            return 0
        return c.rq * self.cap_bps // 10_000

    def order(self, side, mint, amount):
        o = {"side": side, "client_id": "o%d" % self.next_id, "mint": mint}
        self.next_id += 1
        if side == "buy":
            o["quote_lamports"] = str(amount)
        else:
            o["token_amount"] = str(amount)
        o["max_slippage_bps"] = SLIPPAGE_BPS
        return o

    def entry_signal(self, c, slot, relaxed):
        if c.complete or c.create_price is None or c.vt <= 0:
            return False
        age = slot - (c.created_slot if c.created_slot is not None else slot)
        if age < MIN_AGE_SLOTS or age > MAX_AGE_SLOTS:
            return False
        if c.rq < (MIN_RESERVE // 2 if relaxed else MIN_RESERVE):
            return False
        if c.rq > MAX_RESERVE:
            return False
        rise = c.price() / c.create_price if c.create_price > 0 else 0
        if rise < (1.15 if relaxed else MIN_RISE) or rise > MAX_RISE:
            return False
        if len(c.buyers) < (3 if relaxed else MIN_BUYERS):
            return False
        share, volume = c.recent_buy_share(slot)
        if volume <= 0 or share < (0.55 if relaxed else MIN_BUY_SHARE):
            return False
        # not already dumping from its peak
        if c.peak_price > 0 and c.price() < 0.72 * c.peak_price:
            return False
        return True

    # ---------- decision ----------
    def decide(self, batch):
        slot = batch["slot"]
        orders = []
        free = self.free_cash()
        committed = self.committed()
        equity = self.equity()
        if equity > self.peak_equity:
            self.peak_equity = equity
        # drawdown guardrail is 50%: de-risk well before it
        risk_scale = 1.0
        if equity < 0.72 * self.capital:
            risk_scale = 0.0
        elif equity < 0.85 * self.capital:
            risk_scale = 0.5

        # --- exits first: they free position slots and cash ---
        for mint in sorted(self.positions):
            if len(orders) >= self.max_orders:
                break
            tokens, cost = self.positions[mint]
            c = self.coins.get(mint)
            if c is None or c.complete or cost <= 0:
                continue
            if any(o["mint"] == mint for o in self.pending.values()):
                continue
            value = c.sell_value(tokens)
            if value > c.peak_value:
                c.peak_value = value
            ratio = value / cost
            held = slot - (c.entered_slot if c.entered_slot is not None else slot)
            share, volume = c.recent_buy_share(slot, window=300)
            sell_pressure = volume > LAMPORTS // 2 and share < (1 - SELL_PRESSURE_SHARE)
            # until 20 distinct mints are traded, rotate faster: a freed
            # slot is worth more than squeezing a winner, because the
            # distinct-mint guardrail gates any prize at all
            pacing = len(self.traded_mints) < 20
            take_profit = 2.0 if pacing else TAKE_PROFIT
            time_stop = 2500 if pacing else TIME_STOP_SLOTS
            reason = (
                ratio <= STOP_LOSS
                or ratio >= take_profit
                or (c.peak_value >= TRAIL_ARM * cost
                    and value <= TRAIL_GIVEBACK * c.peak_value)
                or (held > time_stop and ratio < 1.08)
                or (sell_pressure and ratio < 1.15)
            )
            if reason:
                orders.append(self.order("sell", mint, tokens))
                free -= self.tx_fee
                committed.discard(mint)

        if risk_scale == 0.0:
            return orders

        # --- pyramid adds into proven winners ---
        for mint in sorted(self.positions):
            if len(orders) >= self.max_orders:
                break
            tokens, cost = self.positions[mint]
            c = self.coins.get(mint)
            if c is None or c.complete or cost >= MAX_COST_PER_MINT:
                continue
            if any(o["mint"] == mint for o in self.pending.values()):
                continue
            if slot - c.last_add_slot < ADD_COOLDOWN_SLOTS:
                continue
            value = c.sell_value(tokens)
            if value < 1.25 * cost:
                continue
            if c.peak_price <= 0 or c.price() < 0.97 * c.peak_price:
                continue
            share, volume = c.recent_buy_share(slot)
            if volume <= 0 or share < 0.55:
                continue
            amount = min(self.size_cap(c), int(ADD_TICKET * risk_scale),
                         MAX_COST_PER_MINT - cost)
            if amount < MIN_TICKET or free < amount + self.tx_fee:
                continue
            orders.append(self.order("buy", mint, amount))
            c.last_add_slot = slot
            c.adds += 1
            free -= amount + self.tx_fee

        # --- new entries, best confirmed survivors first ---
        elapsed = slot - (self.first_slot if self.first_slot is not None else slot)
        # distinct-mint pacing: 20 needed over ~54000 slots (6h). Falling
        # behind the linear pace relaxes the entry bar and switches new
        # mints to small qualifier tickets; late in the window with the
        # guardrail still unmet, any plausible young coin qualifies.
        pace_needed = 20 - len(self.traded_mints)
        behind = 20.0 * elapsed / 54000.0 - len(self.traded_mints)
        relaxed = pace_needed > 0 and (behind > 2.0 or elapsed > 30000)
        # only coins that traded recently can pass the flow tests; scanning
        # every coin ever seen each batch would blow the wall budget
        if len(self.active) > 4000:
            self.active = {m: s for m, s in self.active.items()
                           if slot - s <= MAX_AGE_SLOTS}
        candidates = []
        for mint, last_trade in self.active.items():
            if slot - last_trade > 900:
                continue
            c = self.coins[mint]
            if mint in committed or mint in self.positions:
                continue
            if any(o["mint"] == mint for o in self.pending.values()):
                continue
            if self.entry_signal(c, slot, relaxed):
                share, volume = c.recent_buy_share(slot)
                rise = c.price() / c.create_price if c.create_price else 0
                score = (min(rise, 4.0) * share * min(len(c.buyers), 40)
                         * min(c.rq, 30 * LAMPORTS) / LAMPORTS)
                candidates.append((-score, mint))
        candidates.sort()
        for _neg, mint in candidates:
            if len(orders) >= self.max_orders:
                break
            if len(committed) >= self.max_positions:
                break
            c = self.coins[mint]
            ticket = QUALIFIER_TICKET if (relaxed and mint not in self.traded_mints
                                          and pace_needed > 0) else FIRST_TICKET
            amount = min(self.size_cap(c), int(ticket * risk_scale))
            if amount < MIN_TICKET or free < amount + self.tx_fee:
                continue
            orders.append(self.order("buy", mint, amount))
            if c.entered_slot is None:
                c.entered_slot = slot
            c.last_add_slot = slot
            committed.add(mint)
            free -= amount + self.tx_fee
        return orders


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch" and bot is not None:
            bot.apply(msg)
            orders = bot.decide(msg)
            for o in orders:
                bot.pending[o["client_id"]] = o
                if o["side"] == "buy":
                    bot.traded_mints.add(o["mint"])
            out.write(json.dumps({"type": "reply", "seq": msg["seq"],
                                  "orders": orders}, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()

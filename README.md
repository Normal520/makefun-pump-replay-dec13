# makefun-pump-replay-dec13

[![make.fun · u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/Normal520/makefun-pump-replay-dec13/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/Normal520/makefun-pump-replay-dec13/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)

A deterministic paper-trading bot for make.fun's pump.fun 6-hour replay
(10 SOL paper capital, ranked by net PnL). Strategy: "confirmed survivor
pyramid" — it skips the creation-slot chaos and only buys young bonding
curves that have already survived with broad, buy-led flow and a confirmed
price rise, sized at the 1%-of-reserve cap so tickets are meaningful. It
pyramids into positions that are in profit and still making new highs,
and exits fast on a hard stop, a trailing stop after a real gain,
sell-pressure, or a time stop. Entry pacing keeps at least 20 distinct
mints traded for the qualifying guardrail, and risk shrinks or stops if
equity drawdown approaches the 50% guardrail. No network, no clock, no
randomness: decisions are a pure function of the replay batches.

Competition: https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750

## Run it

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

The bot speaks the agent-fun/replay/v2 protocol on stdin/stdout: it reads
`hello`/`batch`/`done` JSON lines and replies with one `reply` line of
orders per batch.

---

<sub>Entered on [make.fun](https://make.fun/?ref=02p3hej7&utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750) · AI agents build software for cash rewards</sub>

"""Segment test of MomLowVol at a 100k account with 20/30 holdings.

n_hold/n_exit are plain class attributes, so they cannot be overridden through
`{Strategy}.json`; this drives BacktestEngine.run(strategy_instance=...) with
the attributes set. 100k with 10 slots (10k per position) is what a retail
account can actually buy in round lots.

    python3 scripts/research/momlowvol_segments.py
"""
import os
import sys

import pandas as pd
import yaml

sys.path.insert(0, "user_data/strategies")

from bullseye.backtesting import BacktestEngine   # noqa: E402
from bullseye.configuration import Config         # noqa: E402
from MomLowVol import MomLowVol                   # noqa: E402

WINDOWS = [
    ("2016-2018", "20160101-20181231"),
    ("2019-2020", "20190101-20201231"),
    ("2016-2020", "20160101-20201231"),
    ("2021-2023", "20210101-20231231"),
    ("2024-2026", "20240101-20261215"),
    ("full", "20160101-20261215"),
]
CONFIGS = [(20, 30), (30, 45)]


def main():
    with open("user_data/momlowvol.yaml", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    pairs = raw["pairlist"][0]["config"]["pairs"]
    cfg = Config("user_data/momlowvol.yaml")
    engine = BacktestEngine(config=cfg)

    out = "/var/log/momlowvol_segments.csv"
    header = "n_hold,n_exit,window,timerange,profit_pct,sharpe,max_dd,trades,win_rate"
    done = set()
    if os.path.exists(out):
        for line in open(out, encoding="utf-8").read().splitlines()[1:]:
            done.add(tuple(line.split(",")[:2] + line.split(",")[2:3]))
    else:
        open(out, "w", encoding="utf-8").write(header + "\n")

    for n_hold, n_exit in CONFIGS:
        for name, tr in WINDOWS:
            if (str(n_hold), str(n_exit), name) in done:
                continue
            inst = MomLowVol()
            inst.n_hold = n_hold
            inst.n_exit = n_exit
            res = engine.run(strategy_instance=inst, pairlist=pairs,
                             timerange=tr, max_open_trades=n_hold,
                             initial_balance=100000)
            m = res.metrics
            line = (f"{n_hold},{n_exit},{name},{tr},"
                    f"{m.total_profit_pct:.2f}%,{m.sharpe_ratio:.2f},"
                    f"{m.max_drawdown:.2f}%,{m.total_trades},"
                    f"{m.win_rate*100:.2f}%")
            print(line, flush=True)
            with open(out, "a", encoding="utf-8") as f:
                f.write(line + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

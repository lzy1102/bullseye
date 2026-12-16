"""Rolling 3-year stability test for MomLowVol.

For every 12-month step it runs a 3-year backtest and compares the strategy's
equity curve with an equal-weight benchmark of the same 800-name pool, using
one consistent metric implementation for both (the engine's Sharpe and a
hand-computed one need not agree, so both sides are computed here from daily
returns).

Configs: top30 at 100k (the practical 100k setup) and top100 at 1M.

    python3 scripts/research/momlowvol_rolling.py
"""
import glob
import os
import sys

import numpy as np
import pandas as pd
import yaml

sys.path.insert(0, "user_data/strategies")

from bullseye.backtesting import BacktestEngine   # noqa: E402
from bullseye.configuration import Config         # noqa: E402
from MomLowVol import MomLowVol                   # noqa: E402

CONFIGS = [(30, 45, 30, 100000), (100, 150, 100, 1000000)]
YEARS = range(2016, 2025)


def metrics(eq: pd.Series) -> tuple:
    eq = eq.dropna()
    if len(eq) < 30:
        return np.nan, np.nan, np.nan
    ret = eq.pct_change().dropna()
    total = eq.iloc[-1] / eq.iloc[0] - 1
    ann = (1 + total) ** (252 / max(len(ret), 1)) - 1
    sharpe = ret.mean() / ret.std() * np.sqrt(252) if ret.std() > 0 else np.nan
    dd = (eq / eq.cummax() - 1).min()
    return ann, sharpe, dd


def load_bench(data_dir):
    cols = {}
    for p in glob.glob(os.path.join(data_dir, "*-1d.parquet")):
        s = os.path.basename(p)[:-len("-1d.parquet")]
        d = pd.read_parquet(p, columns=["date", "close"])
        d["date"] = pd.to_datetime(d["date"])
        d = d.drop_duplicates("date").set_index("date").sort_index()
        c = pd.to_numeric(d["close"], errors="coerce")
        cols[s] = c.where(c > 0)
    close = pd.DataFrame(cols).sort_index()
    return close.pct_change().mean(axis=1)


def main():
    with open("user_data/momlowvol.yaml", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    pairs = raw["pairlist"][0]["config"]["pairs"]
    cfg = Config("user_data/momlowvol.yaml")
    engine = BacktestEngine(config=cfg)
    bench_ret = load_bench("user_data/data_800")
    print(f"benchmark series: {len(bench_ret)} days", flush=True)

    rows = []
    for n_hold, n_exit, slots, balance in CONFIGS:
        for y in YEARS:
            tr = f"{y}0101-{y+2}1231"
            inst = MomLowVol()
            inst.n_hold = n_hold
            inst.n_exit = n_exit
            res = engine.run(strategy_instance=inst, pairlist=pairs,
                             timerange=tr, max_open_trades=slots,
                             initial_balance=balance)
            eq = pd.Series({pd.Timestamp(t): float(v)
                            for t, v in res.equity_curve}).sort_index()
            s_ann, s_sh, s_dd = metrics(eq)
            b = bench_ret.loc[eq.index[0]:eq.index[-1]]
            b_eq = (1 + b.fillna(0)).cumprod()
            b_ann, b_sh, b_dd = metrics(b_eq)
            line = (f"{n_hold},@[y],{y}-{y+2},{s_ann:.2%},{s_sh:.2f},{s_dd:.2%},"
                    f"{b_ann:.2%},{b_sh:.2f},{b_dd:.2%},{s_sh - b_sh:+.2f}")
            line = line.replace("@[y]", f"{balance}")
            print(line, flush=True)
            rows.append((n_hold, y, s_sh, b_sh, s_ann, b_ann, s_dd, b_dd))
            with open("/var/log/mlv_rolling.csv", "a", encoding="utf-8") as f:
                f.write(line + "\n")

    df = pd.DataFrame(rows, columns=["n_hold", "y", "s_sh", "b_sh", "s_ann",
                                    "b_ann", "s_dd", "b_dd"])
    print("\nsummary (rolling 3y windows, 2016-2024 starts):")
    for n, g in df.groupby("n_hold"):
        print(f"  top{n}: sharpe median {g.s_sh.median():.2f} "
              f"[{g.s_sh.min():.2f}, {g.s_sh.max():.2f}]  "
              f"bench median {g.b_sh.median():.2f}  "
              f"beat bench {int((g.s_sh > g.b_sh).sum())}/{len(g)}  "
              f"excess median {(g.s_sh - g.b_sh).median():+.2f}  "
              f"worst DD {g.s_dd.min():.2%}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

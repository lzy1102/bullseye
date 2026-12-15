"""Refresh the 800-name pool's daily bars with full OHLCV.

Full re-download per symbol rather than appending: baostock adjustflag=2 is
forward-adjusted (前复权), so the whole history is re-based whenever a stock
pays a dividend. Appending new rows to old ones would splice two different
price bases and create fake jumps. A full refresh is ~2s per symbol, so the
cost is the same as an incremental pull anyway.

Atomic: each file is written to a temp path and then renamed, and a failed
query leaves the previous file untouched.

    python3 scripts/research/update_pool.py --data user_data/data_800
"""
import argparse
import glob
import os
import signal
import sys
import time

import baostock as bs
import pandas as pd

FIELDS = ("date,code,open,high,low,close,preclose,volume,amount,turn,"
          "pctChg,peTTM,pbMRQ,isST")


class HardTimeout(Exception):
    pass


def _alarm(signum, frame):
    raise HardTimeout()


def with_timeout(seconds):
    class _Ctx:
        def __enter__(self):
            signal.signal(signal.SIGALRM, _alarm)
            signal.alarm(seconds)

        def __exit__(self, *a):
            signal.alarm(0)
            return False
    return _Ctx()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="user_data/data_800")
    ap.add_argument("--start", default="2014-01-01")
    ap.add_argument("--end", default="")
    ap.add_argument("--max-seconds", type=int, default=0)
    ap.add_argument("--pause", type=float, default=0.1)
    ap.add_argument("--stop-after-empty", type=int, default=15)
    ap.add_argument("--fresh-days", type=int, default=3,
                    help="skip files whose last bar is within this many days of --end")
    args = ap.parse_args()

    end = args.end or pd.Timestamp.today().strftime("%Y-%m-%d")
    files = sorted(glob.glob(os.path.join(args.data, "*-1d.parquet")))
    print(f"pool {len(files)} files, start {args.start}, end {end}", flush=True)

    bs.login()
    t0 = time.time()
    ok = fail = 0
    streak = 0
    for i, fp in enumerate(files, 1):
        if args.max_seconds and time.time() - t0 > args.max_seconds:
            print(f"time budget reached at {i}", flush=True)
            break
        if args.fresh_days:
            try:
                last = pd.read_parquet(fp, columns=["date"])["date"].max()
                if last >= pd.Timestamp(end) - pd.Timedelta(days=args.fresh_days):
                    continue
            except Exception:
                pass
        sym = os.path.basename(fp)[:-len("-1d.parquet")]
        code = ("sh." if sym.endswith(".SH") else "sz.") + sym.split(".")[0]
        try:
            with with_timeout(180):
                rs = bs.query_history_k_data_plus(code, FIELDS,
                                                  start_date=args.start,
                                                  end_date=end, frequency="d",
                                                  adjustflag="2")
                rows = []
                while rs.next():
                    rows.append(rs.get_row_data())
                fields = rs.fields
        except (HardTimeout, OSError) as e:
            print(f"  timeout {sym}: {type(e).__name__}", flush=True)
            rows = []
        if not rows:
            fail += 1
            streak += 1
            if streak >= args.stop_after_empty:
                print(f"throttled: {streak} empty in a row, stop", flush=True)
                break
        else:
            streak = 0
            d = pd.DataFrame(rows, columns=fields)
            for c in d.columns:
                if c not in ("date", "code"):
                    d[c] = pd.to_numeric(d[c], errors="coerce")
            d["date"] = pd.to_datetime(d["date"])
            d = d[d["volume"] > 0].drop_duplicates("date").sort_values("date")
            tmp = fp + ".tmp"
            d.to_parquet(tmp, index=False)
            os.replace(tmp, fp)
            ok += 1
        time.sleep(args.pause)
        if i % 25 == 0:
            print(f"  {i}/{len(files)} ok={ok} fail={fail} "
                  f"{time.time()-t0:.0f}s", flush=True)
    bs.logout()
    print(f"done: ok={ok} fail={fail} in {time.time()-t0:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())

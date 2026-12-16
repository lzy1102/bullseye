"""MomLowVol - 12-1 动量 + 60 日低波，800 只池（HS300+ZZ500），持有 100 只。

来源: docs/多因子指数增强_实验归档.md 第十节
  800 只池 2016-2026，月频，费 0.1%/边：
    top100 mom+lowvol  CAGR 17.02%，回撤 -31.1%，Sharpe 0.98，年换手 7.3x
    分段 Sharpe 1.09 (2016-20) / 0.89 (2021-26)，两段都跑赢等权 (0.75/0.71)
  参数敏感性: 只有 12-1 动量 + 60 日波动率两个窗口都成立
  (6-1 → 1.13/0.64, 3-1 → 0.94/0.37, 120日波动 → 1.06/0.67)

规则（全部因果，只用当日及之前的数据）:
  1. 因子: mom = close[t-21] / close[t-252] - 1；vol = 60 日收益率标准差
  2. 截面标准化后合成 score = z(mom) - z(vol)
  3. 每月第一个交易日调仓：买 score 前 n_hold，卖出掉出前 n_exit 的
  4. 等权，每只 = 总权益 / n_hold，无止损无止盈（纯因子，慢换手）

垃圾股过滤（默认开 ST/低价/低流动性，关趋势线）:
  800 池本身只含当前在市指数成分股，退市股天然进不来，ST 也极少。
  实测全窗 2016-2026（100 万）:
    不过滤                 +363.4%  Sharpe 0.96  回撤 -22.7%
    ST+低价+流动性         +323.1%  Sharpe 0.87  回撤 -25.7%
    再加 250 日均线         +213.5%  Sharpe 0.66  回撤 -32.7%
  趋势过滤把"跌破年线但随后反弹"的票全部排除，且熊市候选池几乎清空、
  被迫集中在少数票上，所以回撤反而更大。默认关闭，需要时 trend_ma=250。

执行层（第十二节实测，8100 笔）:
  次日开盘成交比回测假设的当日收盘便宜 6bp → 不需要额外扣执行成本；
  -1% 限价抢回调成交率仅 65%，年化 -3% → 必须市价单，不要挂限价。
"""
import numpy as np
import pandas as pd
from pandas import DataFrame

from bullseye.strategy import IStrategy


class MomLowVol(IStrategy):
    INTERFACE_VERSION = 3

    timeframe = "1d"
    startup_candle_count = 280
    can_short = False

    minimal_roi: dict = {}
    stoploss: float = 0.0
    trailing_stop = False
    position_adjustment_enable = False

    # 组合
    n_hold: int = 100
    n_exit: int = 150          # 缓冲区：掉出前 150 才卖，避免边界抖动
    # 垃圾股过滤（用户要求：ST、常年下跌、退市的一律不碰）
    quality_filter: bool = True
    exclude_st: bool = True
    min_price: float = 3.0            # 低价股（面值退市风险）
    min_amount: float = 5.0e7        # 20 日均成交额，流动性
    trend_ma: int = 0                # >0 时要求站上该均线；250 实测 -0.30 Sharpe、回撤 +7pp

    monthly: bool = True      # 只在每月第一个交易日调仓
    entry_window: int = 3     # 调仓日之后仍可建仓的交易日数（防止先卖后买挤不出仓位）
    pool: tuple = ()

    FACTOR_COLS = ("mom", "vol")
    FILTER_COLS = ("cl", "ma250", "amt20", "st")

    debug: bool = False

    def __init__(self):
        self._store: dict = {}
        self._cache_key = None
        self._cache_top = set()
        self._cache_top2 = set()
        self._dbg = {}
        self._dbg_month = None

    def populate_indicators(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        close = dataframe["close"]
        dataframe["mom"] = close.shift(21) / close.shift(252) - 1
        dataframe["vol"] = close.pct_change().rolling(60).std()
        dataframe["cl"] = close
        dataframe["ma250"] = close.rolling(self.trend_ma).mean()
        dataframe["amt20"] = dataframe["amount"].rolling(20).mean()
        dataframe["st"] = pd.to_numeric(
            dataframe["isST"] if "isST" in dataframe else 0,
            errors="coerce").fillna(0)

        dates = pd.to_datetime(dataframe["date"]).values
        if len(dates):
            month = pd.Series(dates).dt.to_period("M").to_numpy()
            is_rebal = np.r_[True, month[1:] != month[:-1]]
        else:
            is_rebal = np.zeros(0, dtype=bool)

        pair = metadata.get("pair")
        if pair:
            self._store[pair] = {
                "dates": dates,
                "is_rebal": is_rebal,
                **{
                    col: pd.to_numeric(
                        dataframe[col], errors="coerce"
                    ).to_numpy(dtype=float)
                    for col in self.FACTOR_COLS + self.FILTER_COLS
                },
            }
        return dataframe

    def populate_entry_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe.loc[
            (dataframe["volume"] > 0),
            ["enter_long", "enter_tag"],
        ] = (1, "momlowvol")
        return dataframe

    def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe["exit_long"] = 0
        return dataframe

    # ------------------------------------------------------------------ 截面排名
    def _snapshots(self, current_time) -> dict:
        try:
            ts = pd.Timestamp(current_time).to_datetime64()
        except Exception:
            return {}
        pairs = self.pool if self.pool else list(self._store.keys())
        snap = {}
        for p in pairs:
            data = self._store.get(p)
            if not data:
                continue
            idx = int(np.searchsorted(data["dates"], ts, side="right")) - 1
            if idx < 0:
                continue
            row = {col: data[col][idx] for col in self.FACTOR_COLS}
            if any(pd.isna(v) for v in row.values()):
                continue
            if self.quality_filter:
                if self.exclude_st and data["st"][idx] >= 1:
                    continue
                px = data["cl"][idx]
                if not np.isfinite(px) or px < self.min_price:
                    continue
                if data["amt20"][idx] < self.min_amount:
                    continue
                ma = data["ma250"][idx]
                if self.trend_ma and (not np.isfinite(ma) or px < ma):
                    continue
            snap[p] = row
        return snap

    def _top_sets(self, current_time):
        key = str(current_time)
        if key == self._cache_key:
            return self._cache_top, self._cache_top2
        snap = self._snapshots(current_time)
        top, top2 = set(), set()
        if len(snap) >= 30:
            df = pd.DataFrame(snap).T.astype(float)
            z = (df - df.mean()) / df.std().replace(0, np.nan)
            score = (z["mom"] - z["vol"]).dropna()
            top = set(score.nlargest(self.n_hold).index)
            top2 = set(score.nlargest(self.n_exit).index)
        self._cache_key = key
        self._cache_top = top
        self._cache_top2 = top2
        return top, top2

    def _in_rebal_window(self, pair: str, current_time, window: int) -> bool:
        """今天是调仓日（当月第一个交易日）或其后 window 个交易日内。"""
        data = self._store.get(pair)
        if not data:
            return True
        ts = pd.Timestamp(current_time).to_datetime64()
        idx = int(np.searchsorted(data["dates"], ts, side="right")) - 1
        if idx < 0:
            return True
        flags = data["is_rebal"]
        for j in range(idx, max(-1, idx - window - 1), -1):
            if flags[j]:
                return True
        return False

    # ------------------------------------------------------------------ 钩子
    def confirm_trade_entry(
        self, pair: str, order_type: str, amount: float, rate: float,
        time_in_force: str, current_time, entry_tag, side: str, **kwargs,
    ) -> bool:
        if entry_tag != "momlowvol":
            return True
        top, _ = self._top_sets(current_time)
        ok_window = (not self.monthly) or self._in_rebal_window(
            pair, current_time, self.entry_window)
        ok = ok_window and (not top or pair in top)
        if self.debug:
            k = str(current_time)[:7]
            if k != self._dbg_month:
                if self._dbg_month and self._dbg:
                    print(f"[DBG {self._dbg_month}] calls={self._dbg.get('n',0)} "
                          f"in_top={self._dbg.get('top',0)} "
                          f"window_fail={self._dbg.get('win',0)} "
                          f"accept={self._dbg.get('accept',0)} "
                          f"stake_calls={self._dbg.get('stake',0)} "
                          f"store={len(self._store)} top_size={len(top)}", flush=True)
                self._dbg_month = k
                self._dbg = {}
            self._dbg['n'] = self._dbg.get('n', 0) + 1
            if pair in top:
                self._dbg['top'] = self._dbg.get('top', 0) + 1
            if not ok_window:
                self._dbg['win'] = self._dbg.get('win', 0) + 1
            if ok:
                self._dbg['accept'] = self._dbg.get('accept', 0) + 1
        return ok

    def custom_exit(
        self, pair: str, trade, current_time, current_rate: float,
        current_profit: float, **kwargs,
    ):
        if self.monthly and not self._in_rebal_window(pair, current_time, 0):
            return None
        _, top2 = self._top_sets(current_time)
        if top2 and pair not in top2:
            return "rank_out"
        return None

    def custom_stake_amount(
        self, pair: str, current_time, current_rate: float,
        proposed_stake: float, min_stake, max_stake: float,
        leverage: float, entry_tag, side: str, **kwargs,
    ):
        # 交给引擎的 stake_amount='unlimited'（可用资金 / 剩余槽位）：
        # 自己算 total/n_hold 会和它打架，实测只开满 ~59/100 个槽位。
        if self.debug:
            k = str(current_time)[:7]
            if k == self._dbg_month:
                self._dbg['stake'] = self._dbg.get('stake', 0) + 1
        return None

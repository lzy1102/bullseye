#!/bin/bash
# 在 800 只大池上批量筛策略：10 万本金、10 个槽位、2021-2026。
# 结果逐行写入 /var/log/screen800.csv（每跑完一个就落盘，可随时查看）。
cd /opt/bullseye || exit 1

LIST="${LIST:-TrendFollowSpot TurtleATR VolPriceSpot RSIPlain Supermarket SupermarketTrend EntryExhaust EntryPullback MacdCandle SqueezeBreakSpot CoilBreakRetest WideMultiFactor DcaFixed BreakRot TrendRot2 PeadDrift TopRot MomRot}"

CSV=/var/log/screen800.csv
[ -f "$CSV" ] || echo "strategy,timerange,profit_pct,sharpe,max_dd,trades,win_rate,pf,status" > "$CSV"

for s in $LIST; do
    if grep -q "^$s," "$CSV"; then
        echo "skip $s (already done)"
        continue
    fi
    echo "[$(date '+%F %T')] running $s"
    out=$(timeout 2400 ./run.sh --dev backtesting --strategy "$s" \
        --config user_data/screen800.yaml \
        --timerange 20210101-20261010 \
        --initial-balance 100000 --max-open-trades 10 2>&1)
    rc=$?
    row=$(printf '%s' "$out" | python3 -c "
import sys, re
txt = sys.stdin.read()
def get(label):
    m = re.search(label + r'\s*│\s*([^│\n]+)', txt)
    return m.group(1).strip() if m else ''
vals = [get(x) for x in ('Total Profit %', 'Sharpe Ratio', 'Max Drawdown',
                        'Total Trades', 'Win Rate')]
print(','.join(vals))
")
    if [ -z "$row" ] || [ "$rc" -ne 0 ]; then
        echo "$s,2021-2026,,,,,,ERROR(rc=$rc)" >> "$CSV"
    else
        echo "$s,2021-2026,$row,ok" >> "$CSV"
    fi
    tail -1 "$CSV"
done
echo "[$(date '+%F %T')] screening done"

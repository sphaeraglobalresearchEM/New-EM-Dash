"""
Refresh the dashboard's data files. Run daily by GitHub Actions
(.github/workflows/update-data.yml), or by hand:

    FRED_API_KEY=xxxx python update_data.py

Writes:
  data/macro.csv     policy rate, 10Y yield, inflation, real rate (+ dates, sources)
  data/snapshot.csv  full table incl. equity/FX, for Datawrapper / Substack
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

import em_data

DATA_DIR = Path(__file__).parent / "data"


def main() -> int:
    DATA_DIR.mkdir(exist_ok=True)
    fred_key = os.environ.get("FRED_API_KEY") or None

    macro = em_data.build_macro_table(fred_api_key=fred_key)
    if macro.empty or macro["Policy Rate"].notna().sum() == 0:
        print("No macro data fetched; keeping the existing files.", file=sys.stderr)
        return 1

    tickers = [t for i in em_data.EM_MARKETS.values() for t in (i['index'], i['currency'])]
    hist = em_data.fetch_yf_histories(tickers)
    lookup = lambda t, period: hist.get(t, pd.DataFrame())
    market_rows = [em_data.build_market_row(c, i, lookup) for c, i in em_data.EM_MARKETS.items()]
    markets = pd.DataFrame(market_rows)

    snapshot = markets.merge(macro, on="Country", how="left")
    snapshot.insert(0, "Updated (UTC)", datetime.now(timezone.utc).strftime("%Y-%m-%d"))

    macro.to_csv(DATA_DIR / "macro.csv", index=False)
    snapshot.to_csv(DATA_DIR / "snapshot.csv", index=False)

    print(macro[["Country", "Policy Rate", "Policy Source", "Inflation",
                 "Inflation Source", "10Y Yield", "Real Rate"]].to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())

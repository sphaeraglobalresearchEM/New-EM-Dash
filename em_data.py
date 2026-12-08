"""
SPHAERA EM DATA LAYER
=====================

All data fetching for the Sphaera EM dashboard lives here, with no Streamlit
code, so the same logic runs in two places:

  1. update_data.py  (run daily by GitHub Actions) -> writes data/*.csv
  2. sphaera_dashboard.py (Streamlit) -> reads data/macro.csv, or fetches live

Sources (all free):
  - BIS policy rates (WS_CBPOL, daily)      : policy rates, ~1-week lag
  - BIS consumer prices (WS_LONG_CPI, monthly): CPI YoY, ~1-2 month lag
  - FRED / OECD (monthly, needs free key)   : 10Y yields for OECD members
  - World Bank (annual)                     : last-resort inflation fallback
  - Yahoo Finance (yfinance)                : equity ETFs + FX

For every macro field the MOST RECENT dated value wins across the automatic
sources and the manual overrides below. So overrides only matter for markets
the free APIs don't cover (e.g. Nigeria, Egypt, Vietnam, Taiwan) or when you
enter a central-bank decision before BIS has published it.
"""

from __future__ import annotations

import io
from datetime import datetime
from typing import Callable, Optional

import pandas as pd
import requests

HTTP_TIMEOUT = 30

# ============================================================================
# FRED series IDs follow OECD's Main Economic Indicators pattern:
#   Central bank policy rate:  IRSTCB01[CC]M156N   (monthly)
#   10Y govt bond yield:       IRLTLT01[CC]M156N   (monthly)
# These are republished by FRED from OECD MEI. Coverage is uneven for non-OECD EMs.
# For non-covered countries, fields stay None and render as "—".

EM_MARKETS = {
    # Latin America
    'Brazil':       {'flag': '🇧🇷', 'region': 'LatAm', 'index': 'EWZ',  'currency': 'BRL=X',
                     'fred_policy': 'IRSTCB01BRM156N', 'fred_10y': None,             'wb': 'BRA'},
    'Mexico':       {'flag': '🇲🇽', 'region': 'LatAm', 'index': 'EWW',  'currency': 'MXN=X',
                     'fred_policy': 'IRSTCB01MXM156N', 'fred_10y': 'IRLTLT01MXM156N', 'wb': 'MEX'},
    'Argentina':    {'flag': '🇦🇷', 'region': 'LatAm', 'index': 'ARGT', 'currency': 'ARS=X',
                     'fred_policy': None,              'fred_10y': None,             'wb': 'ARG'},
    'Chile':        {'flag': '🇨🇱', 'region': 'LatAm', 'index': 'ECH',  'currency': 'CLP=X',
                     'fred_policy': 'IRSTCB01CLM156N', 'fred_10y': 'IRLTLT01CLM156N', 'wb': 'CHL'},
    'Colombia':     {'flag': '🇨🇴', 'region': 'LatAm', 'index': 'COLO', 'currency': 'COP=X',
                     'fred_policy': 'IRSTCB01COM156N', 'fred_10y': 'IRLTLT01COM156N', 'wb': 'COL'},

    # Asia
    'China':        {'flag': '🇨🇳', 'region': 'Asia', 'index': 'FXI',  'currency': 'CNY=X',
                     'fred_policy': 'IRSTCB01CNM156N', 'fred_10y': None,             'wb': 'CHN'},
    'India':        {'flag': '🇮🇳', 'region': 'Asia', 'index': 'EPI',  'currency': 'INR=X',
                     'fred_policy': 'IRSTCB01INM156N', 'fred_10y': None,             'wb': 'IND'},
    'Indonesia':    {'flag': '🇮🇩', 'region': 'Asia', 'index': 'EIDO', 'currency': 'IDR=X',
                     'fred_policy': 'IRSTCB01IDM156N', 'fred_10y': None,             'wb': 'IDN'},
    'Thailand':     {'flag': '🇹🇭', 'region': 'Asia', 'index': 'THD',  'currency': 'THB=X',
                     'fred_policy': None,              'fred_10y': None,             'wb': 'THA'},
    'South Korea':  {'flag': '🇰🇷', 'region': 'Asia', 'index': 'EWY',  'currency': 'KRW=X',
                     'fred_policy': 'IRSTCB01KRM156N', 'fred_10y': 'IRLTLT01KRM156N', 'wb': 'KOR'},
    'Vietnam':      {'flag': '🇻🇳', 'region': 'Asia', 'index': 'VNM',  'currency': 'VND=X',
                     'fred_policy': None,              'fred_10y': None,             'wb': 'VNM'},
    'Philippines':  {'flag': '🇵🇭', 'region': 'Asia', 'index': 'EPHE', 'currency': 'PHP=X',
                     'fred_policy': None,              'fred_10y': None,             'wb': 'PHL'},
    'Malaysia':     {'flag': '🇲🇾', 'region': 'Asia', 'index': 'EWM',  'currency': 'MYR=X',
                     'fred_policy': None,              'fred_10y': None,             'wb': 'MYS'},
    'Taiwan':       {'flag': '🇹🇼', 'region': 'Asia', 'index': 'EWT',  'currency': 'TWD=X',
                     'fred_policy': None,              'fred_10y': None,             'wb': 'TWN'},
    'Japan':        {'flag': '🇯🇵', 'region': 'Asia', 'index': 'EWJ',  'currency': 'JPY=X',
                     'fred_policy': 'IRSTCB01JPM156N', 'fred_10y': 'IRLTLT01JPM156N', 'wb': 'JPN'},

    # EMEA
    'Turkey':       {'flag': '🇹🇷', 'region': 'EMEA', 'index': 'TUR',  'currency': 'TRY=X',
                     'fred_policy': 'IRSTCB01TRM156N', 'fred_10y': 'IRLTLT01TRM156N', 'wb': 'TUR'},
    'Poland':       {'flag': '🇵🇱', 'region': 'EMEA', 'index': 'EPOL', 'currency': 'PLN=X',
                     'fred_policy': 'IRSTCB01PLM156N', 'fred_10y': 'IRLTLT01PLM156N', 'wb': 'POL'},
    'UAE':          {'flag': '🇦🇪', 'region': 'EMEA', 'index': 'UAE',  'currency': 'AED=X',
                     'fred_policy': None,              'fred_10y': None,             'wb': 'ARE'},
    'Saudi Arabia': {'flag': '🇸🇦', 'region': 'EMEA', 'index': 'KSA',  'currency': 'SAR=X',
                     'fred_policy': None,              'fred_10y': None,             'wb': 'SAU'},
    'Hungary':      {'flag': '🇭🇺', 'region': 'EMEA', 'index': '^HTL', 'currency': 'HUF=X',
                     'fred_policy': 'IRSTCB01HUM156N', 'fred_10y': 'IRLTLT01HUM156N', 'wb': 'HUN'},

    # Africa
    'South Africa': {'flag': '🇿🇦', 'region': 'Africa', 'index': 'EZA', 'currency': 'ZAR=X',
                     'fred_policy': 'IRSTCB01ZAM156N', 'fred_10y': None,             'wb': 'ZAF'},
    # Morocco/Egypt: no working US-listed ETF on Yahoo, so use MSCI's USD country indices
    # (^CASE30 only returns today's quote, no history). 'label' is what the Index column shows.
    'Morocco':      {'flag': '🇲🇦', 'region': 'Africa', 'index': '^105765-USD-STRD', 'label': 'MSCI Morocco (USD)',
                     'currency': 'MAD=X',
                     'fred_policy': None,              'fred_10y': None,             'wb': 'MAR'},
    # Nigeria: Yahoo has no NGX history (^NGSEINDX is dead, NGE ETF delisted), so returns come
    # from NGX_ASI_CLOSES below, converted to USD with NGN=X.
    'Nigeria':      {'flag': '🇳🇬', 'region': 'Africa', 'index': None, 'label': 'NGX All-Share (USD)',
                     'manual_closes': 'NGX_ASI_CLOSES', 'currency': 'NGN=X',
                     'fred_policy': None,              'fred_10y': None,             'wb': 'NGA'},
    'Egypt':        {'flag': '🇪🇬', 'region': 'Africa', 'index': '^105766-USD-STRD', 'label': 'MSCI Egypt (USD)',
                     'currency': 'EGP=X',
                     'fred_policy': None,              'fred_10y': None,             'wb': 'EGY'},
}

# ─── NGX ALL-SHARE INDEX CLOSES (manual) ─────────────────────────────────────
# Yahoo Finance has no Nigerian equity history. Update these four levels when you refresh
# (NGX daily market report, Nairametrics or Proshare). Returns are converted to USD with NGN=X.
#   latest     - most recent close
#   1m         - close about one month before 'latest'
#   3m         - close about three months before 'latest'
#   year_start - last close of the previous year
# Last reviewed: Dec 8, 2026. The 3m and year_start levels are derived from reported
# YTD (+51.24% at Dec 8) and QTD (+1.41% at Nov 20) returns.
NGX_ASI_CLOSES = {
    'latest':     ('2026-12-08', 235347.49),
    '1m':         ('2026-11-06', 248877.22),
    '3m':         ('2026-09-30', 244216.00),
    'year_start': ('2025-12-31', 155614.00),
}



# BIS reference-area codes (ISO 2-letter). BIS does not cover every market:
# at last check NG, EG, VN, AE (policy rate) and TW, CI are missing, so those
# fall back to the manual overrides below.
BIS_CODES = {
    'Brazil': 'BR', 'Mexico': 'MX', 'Argentina': 'AR', 'Chile': 'CL', 'Colombia': 'CO',
    'China': 'CN', 'India': 'IN', 'Indonesia': 'ID', 'Thailand': 'TH', 'South Korea': 'KR',
    'Vietnam': 'VN', 'Philippines': 'PH', 'Malaysia': 'MY', 'Taiwan': 'TW', 'Japan': 'JP',
    'Turkey': 'TR', 'Poland': 'PL', 'UAE': 'AE', 'Saudi Arabia': 'SA', 'Hungary': 'HU',
    'South Africa': 'ZA', 'Morocco': 'MA', 'Nigeria': 'NG', 'Egypt': 'EG',
}


# ============================================================================
# MANUAL OVERRIDES  (edit these; newest date wins against the APIs)
# ============================================================================

# ─── MANUAL POLICY RATE OVERRIDES ──────────────────────────────────────
# FRED's OECD series lag by 1-3 months and don't cover most non-OECD EMs.
# We override with the most recent confirmed central-bank decision.
# Update these after each central bank meeting. Format: (rate_pct, decision_date_iso)
# Sources: each country's central bank press releases (BCB, Banxico, RBI, BoK, etc.)
# Last reviewed: May 14, 2026
POLICY_RATE_OVERRIDES = {
    # Latin America
    'Brazil':       (13.75, '2026-11-29'),   # BCB Selic held; cut from 14.75
    'Mexico':       (6.25,  '2026-11-07'),   # Banxico cut 25bp from 6.75
    'Argentina':    (29.00, '2026-11-01'),   # BCRA — easing cycle ongoing
    'Chile':        (4.50,  '2026-11-01'),   # BCCh — neutral stance
    'Colombia':     (12.25,  '2026-11-01'),   # BanRep
    # Asia
    'China':        (3.00,  '2026-11-20'),   # PBoC 1Y LPR held 11th month
    'India':        (6.00,  '2026-11-08'),   # RBI repo held; -25bp Dec 2025
    'Indonesia':    (6.00,  '2026-11-22'),   # BI-Rate held 7th month
    'Thailand':     (1.75,  '2026-04-01'),   # BoT — easing earlier
    'South Korea':  (3.25,  '2026-11-10'),   # BoK base held 7th meeting
    'Vietnam':      (4.50,  '2026-11-01'),   # SBV refinancing rate
    'Philippines':  (5.50,  '2026-11-01'),   # BSP — easing cycle
    'Malaysia':     (2.75,  '2026-11-01'),   # BNM Overnight Policy Rate
    'Taiwan':       (2.00,  '2026-11-01'),   # CBC discount rate
    'Japan':        (1.25,  '2026-11-24'),   # BoJ uncollateralized overnight
    # EMEA
    'Turkey':       (36.00, '2026-11-17'),   # CBRT held in April after Mar
    'Poland':       (3.75,  '2026-11-04'),   # NBP cut 25bp from 4.00
    'Hungary':      (5.50,  '2026-11-22'),   # MNB held
    'UAE':          (3.90,  '2026-11-18'),   # CBUAE Base Rate (pegged to Fed)
    'Saudi Arabia': (4.50,  '2026-11-18'),   # SAMA Reverse Repo (pegged to Fed)
    # Africa
    'South Africa': (6.75,  '2026-03-26'),   # SARB held 2nd consecutive meeting
    'Egypt':        (20.00, '2026-11-01'),   # CBE — easing cycle from 27.25
    'Nigeria':      (23.00, '2026-11-01'),   # CBN MPR — cut 50bp from 27.5
    'Morocco':      (2.25,  '2026-11-01'),   # BAM key rate
}


# ─── MANUAL 10Y YIELD OVERRIDES ────────────────────────────────────────
# FRED only covers OECD members. Most EM 10Y yields require manual entry.
# Source: Trading Economics, Investing.com, or local debt management agencies.
# REFRESH SCHEDULE: every 2 weeks (after major macro moves, sooner)
# Format: (yield_pct, observation_date_iso)
# Last reviewed: May 14, 2026
YIELD_OVERRIDES = {
    # Latin America
    'Brazil':       (14.75, '2026-12-7'),   # 10Y NTN-F amid inflation re-pricing
    'Mexico':       (9.23,  '2026-12-7'),   # 10Y M-Bond (FRED covers but stale)
    'Argentina':    (None,  '2026-12-7'),   # No reliable 10Y benchmark
    'Chile':        (6.06,  '2026-12-7'),   # FRED-consistent
    'Colombia':     (12.96, '2026-12-7'),   # 10Y TES
    # Asia
    'China':        (1.56,  '2026-12-7'),   # 10Y CGB — historic lows
    'India':        (7.27,  '2026-12-7'),   # 10Y G-Sec
    'Indonesia':    (7.92,  '2026-12-7'),   # 10Y INDOGB
    'Thailand':     (1.88,  '2026-12-7'),   # 10Y ThaiGB
    'South Korea':  (3.85,  '2026-12-7'),   # 10Y KTB
    'Vietnam':      (4.51,  '2026-12-7'),   # 10Y VGB
    'Philippines':  (7.79,  '2026-12-7'),   # 10Y PHGB
    'Malaysia':     (3.84,  '2026-12-7'),   # 10Y MGS
    'Taiwan':       (1.90,  '2026-12-7'),   # 10Y TWGB
    'Japan':        (2.68,  '2026-12-7'),   # 10Y JGB — rising under BoJ normalization
    # EMEA
    'Turkey':       (34.57, '2026-12-7'),   # 10Y TURKGB
    'Poland':       (6.11,  '2026-12-7'),   # 10Y POLGB
    'Hungary':      (5.35,  '2026-12-7'),   # FRED-consistent
    'UAE':          (4.50,  '2026-05-14'),   # 10Y UAE sovereign USD
    'Saudi Arabia': (4.65,  '2026-05-14'),   # 10Y KSA sovereign USD
    # Africa
    'South Africa': (8.74,  '2026-12-7'),   # 10Y R213/R2030
    'Egypt':        (24.50, '2026-05-14'),   # 10Y EGYTB local
    'Nigeria':      (16.60, '2026-12-7'),   # 10Y FGN local
    'Morocco':      (4.10,  '2026-05-14'),   # 10Y MORGB
}



# ─── Manual Inflation OVERRIDES ──────────────────────────────────────────────
# World Bank inflation is annual and lags 6-12 months. We override with the
# most recent monthly YoY CPI print from each country's statistics agency.
# Update monthly. Format: (cpi_yoy_pct, observation_month_iso)
# Last reviewed: December 7, 2026
CPI_OVERRIDES = {
    # Latin America
    'Brazil':       (4.63,  '2026-04-01'),   # IBGE IPCA
    'Mexico':       (3.75,  '2026-04-01'),   # INEGI
    'Argentina':    (33.10, '2026-04-01'),   # INDEC — disinflating under Milei
    'Chile':        (4.80,  '2026-04-01'),   # INE
    'Colombia':     (6.62,  '2026-04-01'),   # DANE
    # Asia
    'China':        (0.70,  '2026-04-01'),   # NBS — near deflation
    'India':        (6.09,  '2026-04-01'),   # MOSPI
    'Indonesia':    (3.01,  '2026-03-01'),   # BPS
    'Thailand':     (3.13,  '2026-04-01'),   # MoC
    'South Korea':  (2.70,  '2026-03-01'),   # Statistics Korea
    'Vietnam':      (3.14,  '2026-04-01'),   # GSO
    'Philippines':  (7.40,  '2026-04-01'),   # PSA
    'Malaysia':     (1.90,  '2026-03-01'),   # DOSM
    'Taiwan':       (2.30,  '2026-04-01'),   # DGBAS
    'Japan':        (2.30,  '2026-04-01'),   # MIC core CPI
    # EMEA
    'Turkey':       (30.08, '2026-04-01'),   # TÜİK — disinflating but elevated
    'Poland':       (3.10,  '2026-04-01'),   # GUS
    'Hungary':      (2.20,  '2026-04-01'),   # KSH
    'UAE':          (2.10,  '2026-03-01'),   # FCSC
    'Saudi Arabia': (2.04,  '2026-03-01'),   # GASTAT
    # Africa
    'South Africa': (5.20,  '2026-04-01'),   # StatsSA — within target
    'Egypt':        (12.70, '2026-04-01'),   # CAPMAS — easing
    'Nigeria':      (14.06, '2026-03-01'),   # NBS — disinflating
    'Morocco':      (1.90,  '2026-03-01'),   # HCP
}


# ============================================================================
# DATE HELPERS
# ============================================================================

def to_date(value) -> Optional[pd.Timestamp]:
    """Parse '2026-11-07', '2026-12-7', '2026-10' or '2025' into a Timestamp.
    A bare year (World Bank annual data) is treated as mid-year."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    s = str(value).strip()
    if not s:
        return None
    if len(s) == 4 and s.isdigit():
        s = f"{s}-06-30"
    try:
        return pd.Timestamp(s)
    except (ValueError, TypeError):
        return None


def newest(*candidates):
    """Each candidate is (value, date, source). Return the one with the latest
    parseable date and a non-null value, or (None, None, None)."""
    best = (None, None, None)
    best_ts = None
    for value, date, source in candidates:
        if value is None or pd.isna(value):
            continue
        ts = to_date(date)
        if ts is None:
            continue
        if best_ts is None or ts > best_ts:
            best, best_ts = (float(value), ts.strftime('%Y-%m-%d'), source), ts
    return best


# ============================================================================
# FETCHERS (plain functions; the dashboard wraps them in st.cache_data)
# ============================================================================

def fetch_bis_latest(dataflow: str, freq: str, codes: list[str], suffix: str = '') -> dict:
    """Latest non-missing observation per country from the BIS SDMX API, in ONE request.
    Returns {code: (value, 'YYYY-MM-DD' or 'YYYY-MM')}. Empty dict on any failure."""
    key = f"{freq}.{'+'.join(codes)}{suffix}"
    url = f"https://stats.bis.org/api/v2/data/dataflow/BIS/{dataflow}/1.0/{key}"
    try:
        r = requests.get(url, params={'lastNObservations': 10, 'format': 'csv'},
                         timeout=HTTP_TIMEOUT)
        if r.status_code != 200 or not r.text.strip():
            return {}
        df = pd.read_csv(io.StringIO(r.text))
        df['OBS_VALUE'] = pd.to_numeric(df['OBS_VALUE'], errors='coerce')
        df = df.dropna(subset=['OBS_VALUE']).sort_values('TIME_PERIOD')
        out = {}
        for code, g in df.groupby('REF_AREA'):
            last = g.iloc[-1]
            out[str(code)] = (round(float(last['OBS_VALUE']), 2), str(last['TIME_PERIOD']))
        return out
    except Exception:
        return {}


def fetch_bis_policy_rates(codes: list[str]) -> dict:
    return fetch_bis_latest('WS_CBPOL', 'D', codes)


def fetch_bis_cpi_yoy(codes: list[str]) -> dict:
    # Unit 771 = year-on-year % change
    return fetch_bis_latest('WS_LONG_CPI', 'M', codes, suffix='.771')


def fetch_fred_latest(series_id: Optional[str], api_key: Optional[str]) -> tuple:
    """Latest observation for a FRED series. Returns (value, date_iso) or (None, None)."""
    if not series_id or not api_key:
        return None, None
    try:
        r = requests.get(
            "https://api.stlouisfed.org/fred/series/observations",
            params={'series_id': series_id, 'api_key': api_key, 'file_type': 'json',
                    'sort_order': 'desc', 'limit': 1},
            timeout=HTTP_TIMEOUT,
        )
        if r.status_code != 200:
            return None, None
        obs = r.json().get('observations', [])
        if not obs or obs[0].get('value') in (None, '.', ''):
            return None, None
        return round(float(obs[0]['value']), 2), obs[0].get('date')
    except Exception:
        return None, None


def fetch_worldbank_inflation(iso3: str) -> tuple:
    """World Bank annual CPI inflation. Returns (value, year) or (None, None)."""
    try:
        r = requests.get(
            f"https://api.worldbank.org/v2/country/{iso3}/indicator/FP.CPI.TOTL.ZG",
            params={'format': 'json', 'per_page': '5',
                    'date': f'{datetime.now().year - 5}:{datetime.now().year}'},
            timeout=HTTP_TIMEOUT,
        )
        if r.status_code != 200:
            return None, None
        data = r.json()
        if len(data) < 2 or not data[1]:
            return None, None
        for entry in data[1]:
            if entry.get('value') is not None:
                return round(float(entry['value']), 2), entry.get('date')
        return None, None
    except Exception:
        return None, None


def fetch_yf_histories(tickers: list[str], period: str = '1y') -> dict:
    """Download many tickers in ONE Yahoo request (far less likely to be rate-limited
    than one request per ticker). Returns {ticker: DataFrame with a 'Close' column}.
    Tickers that come back empty are retried one by one."""
    tickers = sorted({t for t in tickers if t})
    out = {}
    try:
        import yfinance as yf
        raw = yf.download(tickers, period=period, group_by='ticker', auto_adjust=False,
                          threads=False, progress=False)
        for t in tickers:
            try:
                sub = raw[t] if isinstance(raw.columns, pd.MultiIndex) else raw
                sub = sub.dropna(subset=['Close'])
                if not sub.empty:
                    out[t] = sub
            except Exception:
                pass
    except Exception:
        pass
    for t in tickers:
        if t not in out:
            h = fetch_yf_history(t, period)
            if not h.empty:
                out[t] = h
    return out


def fetch_yf_history(ticker: Optional[str], period: str = '1y') -> pd.DataFrame:
    """Yahoo Finance price history. Empty df on failure."""
    if not ticker:
        return pd.DataFrame()
    try:
        import yfinance as yf
        df = yf.Ticker(ticker).history(period=period, auto_adjust=False)
        return df if not df.empty else pd.DataFrame()
    except Exception:
        return pd.DataFrame()


# ============================================================================
# MACRO TABLE  (policy rate, 10Y yield, inflation, real rate)
# ============================================================================

MACRO_COLUMNS = ['Country', 'Policy Rate', 'Policy Date', 'Policy Source',
                 '10Y Yield', 'Yield Date', 'Yield Source',
                 'Inflation', 'Inflation Date', 'Inflation Source', 'Real Rate']


def build_macro_table(markets: dict = None, fred_api_key: Optional[str] = None,
                      fred_fetch: Callable = None, wb_fetch: Callable = None,
                      bis_policy: dict = None, bis_cpi: dict = None) -> pd.DataFrame:
    """One row per market with the newest available value for each macro field."""
    markets = markets or EM_MARKETS
    fred_fetch = fred_fetch or fetch_fred_latest
    wb_fetch = wb_fetch or fetch_worldbank_inflation
    codes = [BIS_CODES[c] for c in markets if c in BIS_CODES]
    if bis_policy is None:
        bis_policy = fetch_bis_policy_rates(codes)
    if bis_cpi is None:
        bis_cpi = fetch_bis_cpi_yoy(codes)

    rows = []
    for country, info in markets.items():
        code = BIS_CODES.get(country)

        # Policy rate
        bp = bis_policy.get(code, (None, None))
        fp = fred_fetch(info.get('fred_policy'), fred_api_key)
        mp = POLICY_RATE_OVERRIDES.get(country, (None, None))
        policy, policy_date, policy_src = newest(
            (bp[0], bp[1], 'BIS'), (fp[0], fp[1], 'FRED'), (mp[0], mp[1], 'Manual'))

        # 10Y yield
        fy = fred_fetch(info.get('fred_10y'), fred_api_key)
        my = YIELD_OVERRIDES.get(country, (None, None))
        yld, yld_date, yld_src = newest((fy[0], fy[1], 'FRED'), (my[0], my[1], 'Manual'))

        # Inflation
        bc = bis_cpi.get(code, (None, None))
        mc = CPI_OVERRIDES.get(country, (None, None))
        infl, infl_date, infl_src = newest((bc[0], bc[1], 'BIS'), (mc[0], mc[1], 'Manual'))
        if infl is None:
            wv, wy = wb_fetch(info['wb'])
            infl, infl_date, infl_src = newest((wv, wy, 'World Bank'))

        real = round(policy - infl, 2) if policy is not None and infl is not None else None
        rows.append({
            'Country': country,
            'Policy Rate': policy, 'Policy Date': policy_date, 'Policy Source': policy_src,
            '10Y Yield': yld, 'Yield Date': yld_date, 'Yield Source': yld_src,
            'Inflation': infl, 'Inflation Date': infl_date, 'Inflation Source': infl_src,
            'Real Rate': real,
        })
    return pd.DataFrame(rows, columns=MACRO_COLUMNS)


# ============================================================================
# MARKET (EQUITY + FX) HELPERS
# ============================================================================

MAX_STALE_DAYS = 10   # ignore series whose last price is older than this


def _closes(df: pd.DataFrame) -> pd.Series:
    """Clean close series, or empty if the data is missing or stale."""
    if df is None or df.empty or 'Close' not in df:
        return pd.Series(dtype=float)
    closes = df['Close'].dropna()
    if closes.empty:
        return closes
    last = pd.Timestamp(closes.index[-1]).tz_localize(None)
    if (pd.Timestamp.now() - last).days > MAX_STALE_DAYS:
        return pd.Series(dtype=float)
    return closes


def pct_change(df: pd.DataFrame, days: int) -> Optional[float]:
    """Percent change over the last N trading days. None if the series is too short,
    sparse or stale (e.g. thinly covered frontier indices on Yahoo)."""
    closes = _closes(df)
    if len(closes) <= days * 0.8:
        return None
    lookback = min(days, len(closes) - 1)
    current, past = float(closes.iloc[-1]), float(closes.iloc[-lookback - 1])
    return round((current / past - 1) * 100, 2) if past else None


def ytd_change(df: pd.DataFrame) -> Optional[float]:
    closes = _closes(df)
    if closes.empty:
        return None
    ytd = closes[closes.index.year == datetime.now().year]
    if len(ytd) < 20:
        return None
    start, current = float(ytd.iloc[0]), float(closes.iloc[-1])
    return round((current / start - 1) * 100, 2) if start else None


def latest_close(df: pd.DataFrame) -> Optional[float]:
    closes = _closes(df)
    return round(float(closes.iloc[-1]), 4) if not closes.empty else None


def manual_usd_returns(closes: dict, fx_hist: pd.DataFrame) -> dict:
    """USD returns from hand-entered local index closes. fx_hist is Yahoo's USD/local history."""
    out = {'Price': closes['latest'][1], '1M %': None, '3M %': None, 'YTD %': None}
    if fx_hist is None or fx_hist.empty or 'Close' not in fx_hist:
        return out
    fx = fx_hist['Close'].dropna()
    fx.index = pd.DatetimeIndex(fx.index)
    fx.index = fx.index.tz_localize(None).normalize() if fx.index.tz is not None else fx.index.normalize()

    def usd(key):
        date, level = closes[key]
        rate = fx.asof(pd.Timestamp(date))
        return None if pd.isna(rate) or rate == 0 else level / float(rate)

    now = usd('latest')
    for key, col in (('1m', '1M %'), ('3m', '3M %'), ('year_start', 'YTD %')):
        past = usd(key)
        if now is not None and past:
            out[col] = round((now / past - 1) * 100, 2)
    return out


def build_market_row(country: str, info: dict, history: Callable = None) -> dict:
    """Equity ETF + FX stats for one market. `history(ticker, period)` is injectable
    so the dashboard can pass a cached version."""
    history = history or fetch_yf_history
    row = {'Flag': info['flag'], 'Country': country, 'Region': info['region'],
           'Index': info.get('label') or info['index'] or '—'}
    if info.get('manual_closes'):
        row.update(manual_usd_returns(globals()[info['manual_closes']], history(info['currency'], '2y')))
    elif info['index']:
        h = history(info['index'], '1y')
        row.update({'Price': latest_close(h), '1M %': pct_change(h, 21),
                    '3M %': pct_change(h, 63), 'YTD %': ytd_change(h)})
    else:
        row.update({'Price': None, '1M %': None, '3M %': None, 'YTD %': None})
    # Yahoo quotes USD/local: invert so positive = local currency strengthened
    fx = pct_change(history(info['currency'], '3mo'), 21)
    row['FX 1M %'] = -fx if fx is not None else None
    return row

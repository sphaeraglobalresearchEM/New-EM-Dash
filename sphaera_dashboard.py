"""
SPHAERA EMERGING MARKETS DASHBOARD — Live (Free APIs Edition)
==============================================================

Data sources (all free, no paid APIs) — fetching logic lives in em_data.py:
  - Yahoo Finance (yfinance):  Equity ETFs + FX (intraday, live)
  - BIS:                       Central bank policy rates (daily) + CPI inflation (monthly)
  - FRED API:                  10Y govt yields for OECD members (monthly)
  - Manual overrides:          Markets the free APIs don't cover (em_data.py)

Macro data refreshes automatically every weekday via GitHub Actions
(.github/workflows/update-data.yml -> update_data.py -> data/macro.csv).

Streamlit Cloud deployment:
  Add to .streamlit/secrets.toml (or paste into Streamlit Cloud Secrets UI):

      FRED_API_KEY = "your_32_char_key_from_fred"

  Get a free FRED API key at: https://fred.stlouisfed.org/docs/api/api_key.html

Run:
  pip install -r requirements.txt
  streamlit run sphaera_dashboard.py
"""

from __future__ import annotations

import os
from datetime import datetime
from typing import Optional

import streamlit as st
import pandas as pd
import numpy as np
import plotly.express as px
import plotly.graph_objects as go


# ============================================================================
# PAGE CONFIG
# ============================================================================

st.set_page_config(
    page_title="SPHAERA | EM Live Dashboard",
    page_icon="🌍",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown("""
<style>
    .main > div { padding-top: 1rem; }
    .stMetric { background: rgba(30, 41, 59, 0.4); padding: 12px; border-radius: 6px;
                border: 1px solid rgba(71, 85, 105, 0.3); }
    h1, h2, h3 { letter-spacing: -0.02em; }
    [data-testid="stMetricValue"] { font-size: 18px; }
    [data-testid="stMetricLabel"] { font-size: 12px; color: #9CA3AF; }
</style>
""", unsafe_allow_html=True)


# ============================================================================
# SECRETS / API KEYS
# ============================================================================

def get_secret(name: str) -> Optional[str]:
    """Streamlit Cloud uses st.secrets; locally falls back to env var."""
    try:
        if hasattr(st, 'secrets') and name in st.secrets:
            return st.secrets[name]
    except Exception:
        pass
    return os.environ.get(name)

FRED_API_KEY = get_secret('FRED_API_KEY')


# ============================================================================
# DATA  (all fetching logic lives in em_data.py)
# ============================================================================
# Macro data (policy rates, 10Y yields, inflation) is refreshed every weekday by
# GitHub Actions (.github/workflows/update-data.yml) into data/macro.csv.
# If that file is missing or older than 3 days, the app fetches it live instead.
# Equity ETFs and FX are always fetched live from Yahoo Finance.

from pathlib import Path

import em_data
from em_data import EM_MARKETS

MACRO_CSV = Path(__file__).parent / "data" / "macro.csv"
MAX_CSV_AGE_DAYS = 3


@st.cache_data(ttl=600, show_spinner=False)
def fetch_yf_histories(tickers: tuple) -> dict:
    """All equity ETFs + FX pairs in one batched Yahoo request (cached 10 min)."""
    return em_data.fetch_yf_histories(list(tickers))


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def load_macro() -> tuple[pd.DataFrame, str]:
    """Return (macro table, description of where it came from)."""
    if MACRO_CSV.exists():
        age_days = (datetime.now().timestamp() - MACRO_CSV.stat().st_mtime) / 86400
        df_csv = pd.read_csv(MACRO_CSV)
        if age_days <= MAX_CSV_AGE_DAYS and not df_csv.empty:
            return df_csv, "daily auto-update (data/macro.csv)"
    return em_data.build_macro_table(fred_api_key=FRED_API_KEY), "live fetch"


def fetch_all_markets(markets: dict):
    rows, failures = [], []
    tickers = tuple(sorted({t for i in markets.values() for t in (i['index'], i['currency']) if t}))
    hist = fetch_yf_histories(tickers)
    lookup = lambda t, period: hist.get(t, pd.DataFrame())
    for country, info in markets.items():
        try:
            rows.append(em_data.build_market_row(country, info, lookup))
        except Exception as e:
            failures.append((country, str(e)))
    missing = [t for t in tickers if t not in hist]
    if missing:
        failures.append(("Yahoo Finance", "no recent data for " + ", ".join(missing)))

    if not rows:
        return pd.DataFrame(), failures

    df = pd.DataFrame(rows)
    macro, _ = load_macro()
    df = df.merge(macro, on='Country', how='left')
    num_cols = ['Price', '1M %', '3M %', 'YTD %', 'FX 1M %',
                'Policy Rate', '10Y Yield', 'Inflation', 'Real Rate']
    for c in num_cols:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors='coerce')

    order = list(markets.keys())
    df['Country'] = pd.Categorical(df['Country'], categories=order, ordered=True)
    df = df.sort_values('Country').reset_index(drop=True)
    df['Country'] = df['Country'].astype(str)
    return df, failures


# ============================================================================
# UI — HEADER
# ============================================================================

st.markdown("""
<div style='text-align: center; padding: 16px 0 4px 0;'>
    <h1 style='font-size: 42px; color: #3B82F6; margin-bottom: 0; font-weight: 700; letter-spacing: 2px;'>
        🌍 SPHAERA
    </h1>
    <p style='font-size: 14px; color: #60A5FA; margin: 4px 0; letter-spacing: 3px;'>GLOBAL RESEARCH</p>
    <p style='font-size: 16px; color: #9CA3AF; margin-top: 8px; font-weight: 500;'>
        Emerging Markets — Live Intelligence
    </p>
</div>
""", unsafe_allow_html=True)

top1, top2 = st.columns([3, 1])
with top1:
    st.caption(f"📡 Live data · {len(EM_MARKETS)} markets · "
               f"Refresh: {datetime.now().strftime('%Y-%m-%d %H:%M:%S UTC')}")
with top2:
    if st.button("🔄 Refresh Data", width='stretch'):
        st.cache_data.clear()
        st.rerun()

if not FRED_API_KEY:
    st.info(
        "ℹ️ FRED API key not configured, so 10Y yields for OECD members come from manual "
        "overrides only. Add `FRED_API_KEY` to your Streamlit secrets — [get a free key here]"
        "(https://fred.stlouisfed.org/docs/api/api_key.html)."
    )

st.markdown("---")


# ============================================================================
# SIDEBAR
# ============================================================================

with st.sidebar:
    st.markdown("### ⚙️ Filters")

    region_filter = st.multiselect(
        "Region",
        options=['LatAm', 'Asia', 'EMEA', 'Africa'],
        default=['LatAm', 'Asia', 'EMEA', 'Africa'],
    )

    sort_by = st.selectbox(
        "Sort by",
        options=['Country', '1M %', '3M %', 'YTD %', 'FX 1M %',
                 '10Y Yield', 'Policy Rate', 'Real Rate', 'Inflation'],
        index=0,
    )
    sort_desc = st.checkbox("Descending", value=False)

    st.markdown("---")
    st.markdown("### 📡 Data Sources")
    st.caption("**Equity ETFs & FX:** Yahoo Finance (intraday)")
    st.caption("**Policy rates:** BIS (daily) + manual overrides")
    st.caption("**Inflation:** BIS CPI (monthly, ~1-2mo lag) + manual overrides")
    fred_status = "✅ Connected" if FRED_API_KEY else "❌ Not configured"
    st.caption(f"**10Y yields:** FRED/OECD {fred_status} + manual overrides")
    _, macro_origin = load_macro()
    st.caption(f"**Macro data loaded from:** {macro_origin}")

    st.markdown("---")
    with st.expander("ℹ️ About the data"):
        st.markdown("""
**Coverage caveats:**

- **Policy rates** come from the BIS central bank policy rate dataset (daily, about a week's lag). BIS doesn't cover Nigeria, Egypt, Vietnam, UAE or Taiwan, so those use manual overrides.
- **Inflation** is monthly CPI year-on-year from BIS (1-2 month lag). Nigeria, Egypt, Vietnam and Taiwan use manual overrides; World Bank annual data is the last resort.
- **10Y govt yields** come from FRED (OECD members, monthly) or manual overrides. There's no free daily source for most EM 10Y yields.
- For every field, the **most recent dated value wins** across the automatic sources and the overrides in `em_data.py`.
- See **Data dates & sources** under the main table for each figure's date and source.
        """)

    with st.expander("🔧 Setup (Streamlit Cloud)"):
        st.markdown("""
1. Get a free key: [fred.stlouisfed.org](https://fred.stlouisfed.org/docs/api/api_key.html)
2. In Streamlit Cloud → ⋮ menu → **Settings** → **Secrets**
3. Add:
   ```toml
   FRED_API_KEY = "your_32_char_key"
   ```
4. Save. App auto-reloads.
        """)


# ============================================================================
# FETCH DATA
# ============================================================================

with st.spinner(f"Fetching data for {len(EM_MARKETS)} markets in parallel..."):
    df, failures = fetch_all_markets(EM_MARKETS)

if df.empty:
    st.error("Couldn't load market data right now. Try **🔄 Refresh Data** in a minute.")
    if failures:
        for country, err in failures:
            st.text(f"{country}: {err}")
    st.stop()

if failures:
    with st.expander(f"⚠️ {len(failures)} fetch error(s)"):
        for country, err in failures:
            st.text(f"{country}: {err}")

# Filter
df = df[df['Region'].isin(region_filter)].copy()
if df.empty:
    st.warning("No markets selected — adjust region filter in sidebar.")
    st.stop()

# Sort
df = df.sort_values(sort_by, ascending=not sort_desc, na_position='last').reset_index(drop=True)


# ============================================================================
# KEY METRICS
# ============================================================================

st.markdown("### 📊 Market Snapshot")
c1, c2, c3, c4, c5 = st.columns(5)


def metric_or_dash(col, label, df_, value_col, fmt='{:+.1f}%', best='max'):
    valid = df_[df_[value_col].notna()]
    if valid.empty:
        col.metric(label, "—", "no data")
        return
    row = valid.loc[valid[value_col].idxmax()] if best == 'max' else valid.loc[valid[value_col].idxmin()]
    col.metric(label, f"{row['Flag']} {row['Country']}", fmt.format(row[value_col]))


metric_or_dash(c1, "🏆 Best 1M Equity",  df, '1M %',     best='max')
metric_or_dash(c2, "📉 Worst 1M Equity", df, '1M %',     best='min')
metric_or_dash(c3, "🎯 Best YTD",        df, 'YTD %',    best='max')
metric_or_dash(c4, "💱 Strongest FX 1M", df, 'FX 1M %',  best='max')
metric_or_dash(c5, "🔒 Tightest Real Rate", df, 'Real Rate', best='max')

st.markdown("---")


# ============================================================================
# MAIN TABLE
# ============================================================================

st.markdown("### 📋 Market Overview")

META_COLS = ['Policy Date', 'Policy Source', 'Yield Date', 'Yield Source',
             'Inflation Date', 'Inflation Source']
display_df = df.drop(columns=META_COLS, errors='ignore').copy()

def fmt_pct(v):          return f"{v:+.1f}%" if pd.notna(v) else "—"
def fmt_pct_unsigned(v): return f"{v:.2f}%"  if pd.notna(v) else "—"
def fmt_price(v):        return f"{v:,.2f}"  if pd.notna(v) else "—"

format_map = {
    'Price': fmt_price,
    '1M %': fmt_pct, '3M %': fmt_pct, 'YTD %': fmt_pct, 'FX 1M %': fmt_pct,
    '10Y Yield': fmt_pct_unsigned, 'Policy Rate': fmt_pct_unsigned,
    'Inflation': fmt_pct_unsigned,
    'Real Rate': fmt_pct,
}


def color_signed(v):
    if pd.isna(v) or not isinstance(v, (int, float, np.floating)):
        return ''
    if v > 0:
        return 'color: #4ade80; font-weight: 500;'
    if v < 0:
        return 'color: #f87171; font-weight: 500;'
    return ''


def color_real_rate(v):
    if pd.isna(v) or not isinstance(v, (int, float, np.floating)):
        return ''
    if v < -3:
        return 'background-color: rgba(220, 38, 38, 0.30); color: #fca5a5; font-weight: 600;'
    if v < 0:
        return 'background-color: rgba(220, 38, 38, 0.12); color: #fca5a5;'
    if v > 3:
        return 'background-color: rgba(34, 197, 94, 0.30); color: #86efac; font-weight: 600;'
    if v > 0:
        return 'background-color: rgba(34, 197, 94, 0.12); color: #86efac;'
    return ''


styled = display_df.style
for col in ['1M %', '3M %', 'YTD %', 'FX 1M %']:
    if col in display_df.columns:
        styled = styled.map(color_signed, subset=[col])
if 'Real Rate' in display_df.columns:
    styled = styled.map(color_real_rate, subset=['Real Rate'])
styled = styled.format({k: v for k, v in format_map.items() if k in display_df.columns}, na_rep='—')

st.dataframe(styled, width='stretch', height=560, hide_index=True)

st.download_button(
    "📥 Download CSV",
    df.to_csv(index=False),
    f"sphaera_em_{datetime.now().strftime('%Y%m%d_%H%M')}.csv",
    "text/csv",
)

with st.expander("🗓️ Data dates & sources"):
    st.dataframe(df[['Country'] + [c for c in META_COLS if c in df.columns]],
                 width='stretch', hide_index=True)

st.markdown("---")


# ============================================================================
# CHARTS
# ============================================================================

st.markdown("### 📈 Visualisations")
tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs([
    "1M Equity", "YTD Equity", "FX Moves", "Policy vs Inflation", "Real Rates", "10Y Yields"
])

PLOT_BG = '#0F172A'   # solid (matches app theme) so downloaded PNGs aren't transparent
GRID = 'rgba(148,163,184,0.15)'

# Branding stamped on every chart (and on PNGs saved with the chart's camera icon)
BRAND_HANDLE = "@SphaeraResearch  ·  sphaeraglobalresearch.com"
LOGO_PATH = Path(__file__).parent / "assets" / "logo.png"
try:
    from PIL import Image
    LOGO = Image.open(LOGO_PATH) if LOGO_PATH.exists() else None
except Exception:
    LOGO = None

SRC_MARKETS = "Source: Yahoo Finance"
SRC_MACRO = "Source: BIS, FRED, World Bank, central banks"
SRC_YIELDS = "Source: FRED (OECD), national sources"

# Camera-icon download: 2x resolution PNG, ready to post
CHART_CONFIG = {"toImageButtonOptions": {"format": "png", "scale": 2,
                                         "filename": "sphaera_chart"}}


def base_layout(fig, height=600, source=SRC_MACRO):
    fig.update_layout(
        height=height,
        plot_bgcolor=PLOT_BG, paper_bgcolor=PLOT_BG,
        font=dict(color='#E5E7EB', family='system-ui'),
        xaxis=dict(gridcolor=GRID, zerolinecolor=GRID),
        yaxis=dict(gridcolor=GRID, zerolinecolor=GRID),
        margin=dict(l=20, r=20, t=70, b=95),
    )
    # Source line, bottom-left; handle + site, bottom-right (pinned to the
    # figure edge so long x-axis labels never collide with them)
    fig.add_annotation(text=source, xref="paper", yref="paper",
                       x=0, y=0, yshift=-80, xanchor="left", yanchor="bottom",
                       showarrow=False, font=dict(size=11, color="#64748B"))
    fig.add_annotation(text=f"<b>{BRAND_HANDLE}</b>", xref="paper", yref="paper",
                       x=1, y=0, yshift=-80, xanchor="right", yanchor="bottom",
                       showarrow=False, font=dict(size=13, color="#94A3B8"))
    # Logo badge, top-right corner
    if LOGO is not None:
        fig.add_layout_image(dict(source=LOGO, xref="paper", yref="paper",
                                  x=1, y=1.0, sizex=0.12, sizey=0.12,
                                  xanchor="right", yanchor="bottom",
                                  sizing="contain", layer="above"))
    return fig


def show_chart(fig, source=SRC_MACRO):
    st.plotly_chart(base_layout(fig, source=source), width='stretch',
                    config=CHART_CONFIG)


def diverging_bar(df_, col, title, source=SRC_MACRO):
    d = df_[df_[col].notna()].sort_values(col)
    if d.empty:
        st.info(f"No data available for {col}.")
        return
    fig = px.bar(
        d, y='Country', x=col, orientation='h',
        color=col, color_continuous_scale=['#dc2626', '#fbbf24', '#16a34a'],
        color_continuous_midpoint=0, text=col, title=title,
    )
    fig.update_traces(texttemplate='%{text:+.1f}%', textposition='outside')
    show_chart(fig, source)


with tab1:
    diverging_bar(df, '1M %', '1-Month Equity ETF Performance', SRC_MARKETS)

with tab2:
    diverging_bar(df, 'YTD %', f'Year-to-Date Performance ({datetime.now().year})', SRC_MARKETS)

with tab3:
    diverging_bar(df, 'FX 1M %', 'Currency vs USD — 1 Month', SRC_MARKETS)
    st.caption("Positive = local currency strengthened vs USD. Negative = weakened.")

with tab4:
    d = df[df['Policy Rate'].notna() & df['Inflation'].notna()].copy()
    if d.empty:
        st.info("Need both policy rate and inflation data.")
    else:
        d = d.sort_values('Policy Rate', ascending=False)
        fig = go.Figure()
        fig.add_trace(go.Bar(name='Policy Rate', x=d['Country'], y=d['Policy Rate'],
                             marker_color='#60A5FA', text=d['Policy Rate'],
                             texttemplate='%{text:.1f}%', textposition='outside'))
        fig.add_trace(go.Bar(name='Inflation (CPI)', x=d['Country'], y=d['Inflation'],
                             marker_color='#F87171', text=d['Inflation'],
                             texttemplate='%{text:.1f}%', textposition='outside'))
        fig.update_layout(title='Policy Rate vs Inflation', barmode='group', xaxis_tickangle=-45)
        show_chart(fig, SRC_MACRO)

with tab5:
    diverging_bar(df, 'Real Rate', 'Real Policy Rate (Policy Rate − Inflation)')
    st.info("🟢 Positive = restrictive. 🔴 Negative = accommodative (real rates below zero).")

with tab6:
    d = df[df['10Y Yield'].notna()].sort_values('10Y Yield')
    if d.empty:
        st.info("No 10Y yield data available.")
    else:
        fig = px.bar(
            d, y='Country', x='10Y Yield', orientation='h',
            color='10Y Yield', color_continuous_scale='Blues',
            text='10Y Yield', title='10-Year Government Bond Yields',
        )
        fig.update_traces(texttemplate='%{text:.1f}%', textposition='outside')
        show_chart(fig, SRC_YIELDS)

st.markdown("---")
st.caption(
    "SPHAERA Global Research · "
    "Equity/FX: live (5 min cache) · Macro: refreshed every weekday · "
    "Sources: Yahoo Finance, BIS, FRED, World Bank, manual overrides"
)

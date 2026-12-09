"""
t07 — Team profiles CSV -> site JSON (one season)
-------------------------------------------------
Year-scoped port of the repo's convert_data.py. Writes the season's cbb_{Y}.json
under <out_root>/json/data/, plus this season's slice of data/index.json as a
fragment; pipeline.assemble_json combines the fragments into index.json.

POST-BASELINE FIX (reviewed and approved 2026-10-21) — the ONE deliberate difference
from convert_data.py:
    06 writes full_season_record "Excel-safe" with a leading apostrophe ('9-18), and
    convert_data.py passed it through to the JSON. The site's existing JSON has never
    had the apostrophe (9-18), and team.js shows the field as-is. t07 drops ONE
    leading apostrophe from the JSON output only, so every season — the frozen ones
    and 2027 — renders the same. The team profiles CSV (06 / t06) keeps it.
    Consequence for validation: t07's output is compared against the repo JSON; it
    is intentionally NOT byte-identical to convert_data.py run unmodified.

Usage:
    python -m pipeline.team.t07_convert_team_json --year 2018 [--year 2023 ...]
"""

import json

from pipeline.player.json_common import scrub_nan_text

import pandas as pd

from pipeline import config, guard
from pipeline.stage import stage_main


# ── HOME PAGE FILE: home_teams_{Y}.json (current season only) ───────────────────
# The ONE definition of its columns: pipeline.dev.make_home_test_files and
# pipeline.row_invariants.check_home_teams import these, so the schema cannot drift.
# Columnar {"columns": [...], "rows": [[...], ...]}, one row per team, cbb_{Y}.json order.
# Each stat is stored as its raw value (rounded to the site's display precision, from
# js/core.js STAT_CATS / SHOT_CATS formats) + its national percentile `<stat>_pct`
# (0-1, HOME_PCT_DECIMALS). No _conf_pct / _sub_pct / _rank / _z.
HOME_TEAM_ID_COLS = ["team_name", "conference", "power_mid", "full_season_record"]
HOME_PCT_DECIMALS = 3
HOME_TEAM_STATS = {            # stored stat -> decimals of the raw value
    "adj_em": 1, "adj_oe": 1, "adj_de": 1,
    "ppp_diff": 3, "ppp_off_full": 3, "ppp_def_full": 3,
    "residual_diff": 3, "ppp_residual_off": 3, "ppp_residual_def": 3,
    "xPPP_diff": 3, "xPPP_off": 3, "xPPP_def": 3,
    "elite_sos_rate": 3,
    "efg_rate_off": 3, "tov_rate_off": 3, "orb_rate_off": 3, "ft_rate_off": 3, "ft_pct_off": 3,
    "efg_rate_def": 3, "tov_rate_def": 3, "drb_rate_def": 3, "ft_rate_def": 3,
    "ast_pct_off": 3, "ast_pct_def": 3, "blk_pct_def": 3,
    "off_rim_fg": 3, "off_long_twos_fg": 3, "off_threes_fg": 3,
    "def_rim_fg": 3, "def_long_twos_fg": 3, "def_threes_fg": 3,
    "off_rim_rate_total": 3, "off_long_twos_rate_total": 3, "off_threes_rate_total": 3,
    "def_rim_rate_total": 3, "def_long_twos_rate_total": 3, "def_threes_rate_total": 3,
    "adj._t": 1, "talent": 1, "exp.": 2, "avg_hgt.": 1, "eff._hgt.": 1,
    # Spec I (appended): own shots blocked (Torvik "Blked %"; t06 ranks it lower-is-better, so
    # its percentile is already higher = better) and the derived Net ORB% (below)
    "blk_pct_off": 3, "orb_rate_net": 3,
}
# DRB% is stored as the value the site DISPLAYS: core.js STAT_CATS shows orb_rate_def as
# (1 - v). Its percentile is orb_rate_def_pct unchanged: t06 ranks orb_rate_def
# lower-is-better, so a high pct already means a high DRB%.
HOME_TEAM_DERIVED = {"drb_rate_def": "orb_rate_def"}   # stored stat -> source column (1 - v)
# Computed here (no source column): Net ORB% = orb_rate_off - orb_rate_def (the opponents'
# offensive rebound rate), higher = better, and its national percentile within the season,
# home_rank_pct (= t06's pandas rank(pct=True), average ties). The spec names orb_rate_off as
# the source column (an input that exists in every cbb file); the value comes from
# home_team_computed().
HOME_TEAM_COMPUTED = {"orb_rate_net": ("orb_rate_off", "orb_rate_def")}
# TEAM PROFILE DISPLAY ROUNDING (see p107.HOME_PLAYER_X100): every stored stat equals the value
# the Team Profile displays. 0-1 fractions shown as (v*100).toFixed(1)+'%' (STAT_CATS and the
# shot table) are stored as half_up(v*100, 1) / 100; the rest as half_up(v, decimals) (toFixed).
# DRB% is shown as ((1 - v)*100).toFixed(1). The Team Profile's sign on a zero ("+0.000") is
# not reproduced (Home shows "0.000"), accepted (Spec I).
HOME_TEAM_X100 = {"elite_sos_rate", "efg_rate_off", "tov_rate_off", "orb_rate_off", "ft_rate_off",
                  "ft_pct_off", "efg_rate_def", "tov_rate_def", "drb_rate_def", "ft_rate_def",
                  "ast_pct_off", "ast_pct_def", "blk_pct_def", "blk_pct_off", "orb_rate_net",
                  "off_rim_fg", "off_long_twos_fg", "off_threes_fg",
                  "def_rim_fg", "def_long_twos_fg", "def_threes_fg",
                  "off_rim_rate_total", "off_long_twos_rate_total", "off_threes_rate_total",
                  "def_rim_rate_total", "def_long_twos_rate_total", "def_threes_rate_total"}


def home_team_columns():
    cols = list(HOME_TEAM_ID_COLS)
    for stat in HOME_TEAM_STATS:
        cols += [stat, f"{stat}_pct"]
    return cols


def home_team_spec():
    """[(column, source column, decimals or None for identity, transform)] in column order.
    transform: "same", "one_minus" (raw only; its percentile is copied) or "computed" (the value
    is home_team_computed()[row][column]; the source column named is its first input)."""
    spec = [(c, c, None, "same") for c in HOME_TEAM_ID_COLS]
    for stat, dec in HOME_TEAM_STATS.items():
        if stat in HOME_TEAM_COMPUTED:
            src = HOME_TEAM_COMPUTED[stat][0]
            spec.append((stat, src, dec, "computed"))
            spec.append((f"{stat}_pct", src, HOME_PCT_DECIMALS, "computed"))
            continue
        src = HOME_TEAM_DERIVED.get(stat, stat)
        spec.append((stat, src, dec, "one_minus" if stat in HOME_TEAM_DERIVED else "same"))
        spec.append((f"{stat}_pct", f"{src}_pct", HOME_PCT_DECIMALS, "same"))
    return spec


def home_rank_pct(values):
    """National percentile within the season, exactly t06's pandas Series.rank(pct=True)
    (method "average": tied values share the mean of their ranks; rank / number of non-null
    values). Higher value -> higher percentile. None stays None."""
    xs = sorted((v, i) for i, v in enumerate(values) if v is not None)
    n, out, j = len(xs), [None] * len(values), 0
    while j < n:
        k = j
        while k + 1 < n and xs[k + 1][0] == xs[j][0]:
            k += 1
        for t in range(j, k + 1):
            out[xs[t][1]] = ((j + 1 + k + 1) / 2) / n
        j = k + 1
    return out


def home_team_computed(records):
    """Per row {column: unrounded value} for HOME_TEAM_COMPUTED and their percentiles, from the
    cbb rows exactly as the site reads them."""
    out = [{} for _ in records]
    for stat, (a, b) in HOME_TEAM_COMPUTED.items():
        vals = [None if r.get(a) is None or r.get(b) is None else float(r[a]) - float(r[b])
                for r in records]
        for o, v, p in zip(out, vals, home_rank_pct(vals)):
            o[stat], o[f"{stat}_pct"] = v, p
    return out


def home_half_up(v, dec):
    """JS Number.prototype.toFixed(dec): half up (away from zero) on the exact binary value."""
    from decimal import Decimal, ROUND_HALF_UP
    return float(Decimal(float(v)).quantize(Decimal(1).scaleb(-dec), rounding=ROUND_HALF_UP)) + 0.0


def home_round(v, dec, transform="same", col=None):
    """Round one cell for a Home file; None/NaN -> None, identity (dec None) unchanged.
    Stats (col given, not a percentile) get the Team Profile's display rounding."""
    if dec is None:
        return v
    if v is None or (isinstance(v, float) and v != v):
        return None
    v = float(v)
    if transform == "one_minus":
        v = 1 - v
    if col is None or col.endswith("_pct") and col[:-4] in HOME_TEAM_STATS:
        return round(v, dec)                          # percentiles: unchanged
    if col in HOME_TEAM_X100:
        return round(home_half_up(v * 100, dec - 2) / 100, dec) + 0.0
    return home_half_up(v, dec)


def home_team_cell(col, src, dec, tr, record, computed):
    """The stored value of one cell (the ONE definition; row_invariants uses it as the pin)."""
    v = computed[col] if tr == "computed" else record.get(src)
    return home_round(v, dec, "same" if tr == "computed" else tr, col)


def build_home_teams(records):
    """records: cbb_{Y}.json rows (list of dicts) -> the columnar home_teams payload."""
    spec = home_team_spec()
    comp = home_team_computed(records)
    return {"columns": [c for c, *_ in spec],
            "rows": [[home_team_cell(c, src, dec, tr, r, cr) for c, src, dec, tr in spec]
                     for r, cr in zip(records, comp)]}


def run(year, paths):
    season = year

    # ── Load ──────────────────────────────────────────────────────────────────────
    print('Loading CSV...')
    df = pd.read_csv(paths.stage_file("team_profiles", season))
    print(f'  {len(df)} rows, {len(df.columns)} columns')

    # ── Clean full_season_record ──────────────────────────────────────────────────
    df['full_season_record'] = (
        df['full_season_record']
        .astype(str)
        .str.replace('="', '')
        .str.replace('"', '')
    )

    # POST-BASELINE FIX (see module docstring): drop the CSV's Excel-safe leading
    # apostrophe from the JSON output only — "'9-18" -> "9-18".
    df['full_season_record'] = df['full_season_record'].str.removeprefix("'")

    # ── Round numeric columns to reduce file size ─────────────────────────────────
    numeric_cols = df.select_dtypes(include='number').columns
    df[numeric_cols] = df[numeric_cols].round(4)

    # ── Fill NaN with None ────────────────────────────────────────────────────────
    df = df.where(pd.notnull(df), None)

    # ── Save one file per year ────────────────────────────────────────────────────
    years = sorted(df['year'].unique())
    print(f'\nWriting {len(years)} year files...')

    written = []
    for year in years:
        yr_df = df[df['year'] == year]
        records = yr_df.to_dict(orient='records')
        filepath = paths.json_file("data", f"cbb_{year}.json")
        # NaN -> null: `df.where(notnull, None)` above leaves NaN in float columns, which
        # json.dumps writes as the invalid token NaN (the browser's JSON.parse rejects the
        # whole file). Frozen seasons have no missing team values, so their bytes are
        # unchanged; an early-season file does (e.g. dunk FG% before a team's first dunk).
        text = scrub_nan_text(json.dumps(records, separators=(',', ':')))
        written.append(guard.write_text(filepath, text, season=season))
        print(f'  cbb_{year}.json — {len(records)} teams')

    # ── This season's slice of the team/year index ───────────────────────────────
    index = {}
    for year in years:
        yr_df = df[df['year'] == year]
        index[str(year)] = sorted(yr_df['team_name'].tolist())

    guard.write_text(paths.json_fragment(season, "team_index.json"),
                     json.dumps(index, separators=(',', ':')), season=season)

    # ── Home page file (current season only; frozen rebuilds are unchanged) ──────
    if season == config.CURRENT_SEASON:
        from pipeline import row_invariants
        src_path = paths.json_file("data", f"cbb_{season}.json")
        home_path = paths.json_file("data", f"home_teams_{season}.json")
        source = json.loads(src_path.read_text())          # exactly what the site reads
        payload = build_home_teams(source)
        guard.write_text(home_path, json.dumps(payload, separators=(',', ':'), allow_nan=False),
                         season=season)
        row_invariants.check_home_teams(json.loads(home_path.read_text()), source)   # BLOCKING
        print(f'  home_teams_{season}.json — {len(payload["rows"])} teams, invariants PASS')
    return written


if __name__ == "__main__":
    stage_main(run, __doc__)

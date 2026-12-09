"""
p107 — Player profiles CSV -> site JSON (one season)
----------------------------------------------------
Year-scoped port of the repo's convert_player_data.py, Parts 1, 2 and 4:

    layer1_rosters/rosters_{Y}.json      written for the season
    layer2_explorer/players_{Y}.json     written for the season (compact, see below)
    layer3_positional/*                  this season's slice saved as a fragment

Parts 3 (per-player career files) and 5 (players_index.json) span every season by
nature; they are built by pipeline.assemble_json. Output goes to <out_root>/json/,
mirroring the repo layout — never into the repo.

PHASE 4a (reviewed 2026-10-21) — the explorer file is COMPACT: only the 509 columns
the site reads (json_common.EXPLORER_KEEP_COLS), stored columnar as
{"columns": [...], "rows": [[...], ...]}. Same rows, same order, same values as the
full-format file; js/explorer.js loadExplorerYear() rebuilds the records.
legacy_explorer=True (dev only: --legacy-explorer) writes the old full 626-column
array-of-records file instead, byte-for-byte as convert_player_data.py did.

Usage:
    python -m pipeline.player.p107_convert_player_json --year 2018 [--year 2023 ...]
    python -m pipeline.player.p107_convert_player_json --year 2018 --legacy-explorer   (dev)
"""

import os
import sys

import pandas as pd
import numpy as np

from pipeline.player.json_common import (
    clean_for_json, get_compact_explorer_cols, get_explorer_cols, get_roster_cols,
    POSITIONAL_STATS, write_columnar, write_fragment, write_json,
)
from pipeline import config
from pipeline.stage import stage_main


# ── HOME PAGE FILES: home_players_t1_{Y}.json / home_players_t2_{Y}.json ───────
# (current season only). The ONE definition of their columns: pipeline.dev.
# make_home_test_files and pipeline.row_invariants.check_home_players import these.
# Columnar {"columns": [...], "rows": [[...], ...]}, explorer-file row order.
#   t1   = percentile_tier == "Tier 1"
#   t2   = percentile_tier == "Tier 2"
#   Players with no tier are in NEITHER file (Home shows Tier 1 and Tier 2 only).
# Each stat: raw value at display precision (js/explorer.js formats) + national
# percentile `<stat>_pct` (0-1, HOME_PCT_DECIMALS) where one exists. NB the 0-1
# shooting splits are raw stats whose names end in _pct: three_fg_pct -> three_fg_pct_pct.
HOME_PLAYER_ID_COLS = ["player_id", "name", "team", "conference", "power_mid", "class",
                       "position", "percentile_tier", "games", "minutes_per_game"]
HOME_PLAYER_ID_DECIMALS = {"minutes_per_game": 1}     # other identity columns copied as-is
HOME_PCT_DECIMALS = 3
HOME_PLAYER_STATS = {          # stat -> decimals of the raw value
    # Impact
    "bpm": 1, "obpm": 1, "dbpm": 1, "ortg": 1, "drtg": 1, "usage_pct": 1,
    # Scoring
    "ppg": 1, "ppp_used": 3, "ts": 1, "pts_per_40": 1,
    # Shooting (attempts per game: raw only, the floors use them)
    "efg": 1, "three_att_pg": 1, "three_fg_pct": 3, "two_att_pg": 1, "two_fg_pct": 3,
    "ft_att_pg": 1, "ft_pct": 3,
    # Shot profile
    "three_rate": 3, "rim_rate": 3, "midrange_rate": 3, "three_p_per_100": 1, "ft_rate": 3,
    # Playmaking
    "astpg": 1, "ast_tov_ratio": 2, "ast_pct": 1, "tov_pct": 1,
    # Rebounding
    "rebpg": 1, "or_pct": 1, "dr_pct": 1, "reb_per_40": 1,
    # Defense
    "stlpg": 1, "blkpg": 1, "stl_pct": 1, "blk_pct": 1, "stocks_per_40": 1,
}
HOME_PLAYER_NO_PCT = {"three_att_pg", "two_att_pg", "ft_att_pg",   # no percentile column
                      "fga_pg", "rim_att_pg", "rim_made_pg", "midrange_att_pg", "midrange_made_pg"}
# Makes per game, read straight from the explorer file (never attempts x FG%), appended AFTER
# every other column so readers of the older column list are unaffected. No percentile.
# made column -> its attempts column (row_invariants: made <= attempts + 0.05).
HOME_PLAYER_MADE = {"three_made_pg": "three_att_pg", "two_made_pg": "two_att_pg", "ft_made_pg": "ft_att_pg"}
HOME_MADE_DECIMALS = 1
# Zone columns (Spec I), appended AFTER the made columns, in this order: stat -> decimals.
# Per-game attempts / makes and FGA/G have no percentile (HOME_PLAYER_NO_PCT); the two zone
# FG% get their national percentile `<stat>_pct` right after them.
HOME_PLAYER_ZONES = {"fga_pg": 1, "rim_att_pg": 1, "rim_made_pg": 1, "midrange_att_pg": 1,
                     "midrange_made_pg": 1, "rim_fg_pct": 3, "midrange_fg_pct": 3}
HOME_PLAYER_ZONE_MADE = {"rim_made_pg": "rim_att_pg", "midrange_made_pg": "midrange_att_pg"}
HOME_PLAYER_MADE_PAIRS = {**HOME_PLAYER_MADE, **HOME_PLAYER_ZONE_MADE}   # made -> attempts
# EXPLORER DISPLAY ROUNDING. Every stored stat (not the identity columns, not the percentiles)
# is rounded so that Home's string equals the Explorer's string for the same player. The
# Explorer formats the full-precision source with JS toFixed, which rounds the exact binary
# value half UP (away from zero); Python's round() rounds exact ties (x.25, 0.3125) to even,
# and storing that then re-formatting it is a double rounding. So:
#   0-1 fractions the Explorer shows as percentages ((v*100).toFixed(1)): HOME_PLAYER_X100,
#       stored as half_up(v*100, 1) / 100 (3 decimals);
#   everything else (toFixed(d) of the value): half_up(v, d).
# The one known remaining difference is the Explorer's sign on a zero (fmtSignE shows "+0.0" /
# "-0.0" for BPM values that round to zero; Home shows "0.0"), accepted (Spec I).
HOME_PLAYER_X100 = {"three_fg_pct", "two_fg_pct", "ft_pct", "three_rate", "rim_rate",
                    "midrange_rate", "ft_rate", "rim_fg_pct", "midrange_fg_pct"}
HOME_PLAYER_HALF_UP = (set(HOME_PLAYER_STATS) | set(HOME_PLAYER_MADE) | set(HOME_PLAYER_ZONES))
HOME_TIER1 = "Tier 1"
HOME_TIER2 = "Tier 2"


def home_player_columns():
    cols = list(HOME_PLAYER_ID_COLS)
    for stat in HOME_PLAYER_STATS:
        cols.append(stat)
        if stat not in HOME_PLAYER_NO_PCT:
            cols.append(f"{stat}_pct")
    cols.extend(HOME_PLAYER_MADE)
    for stat in HOME_PLAYER_ZONES:
        cols.append(stat)
        if stat not in HOME_PLAYER_NO_PCT:
            cols.append(f"{stat}_pct")
    return cols


def home_player_spec():
    """[(column, source column, decimals or None for copied-as-is)] in column order."""
    spec = [(c, c, HOME_PLAYER_ID_DECIMALS.get(c)) for c in HOME_PLAYER_ID_COLS]
    for stat, dec in HOME_PLAYER_STATS.items():
        spec.append((stat, stat, dec))
        if stat not in HOME_PLAYER_NO_PCT:
            spec.append((f"{stat}_pct", f"{stat}_pct", HOME_PCT_DECIMALS))
    spec.extend((c, c, HOME_MADE_DECIMALS) for c in HOME_PLAYER_MADE)
    for stat, dec in HOME_PLAYER_ZONES.items():
        spec.append((stat, stat, dec))
        if stat not in HOME_PLAYER_NO_PCT:
            spec.append((f"{stat}_pct", f"{stat}_pct", HOME_PCT_DECIMALS))
    return spec


def _home_round(v, dec):
    if dec is None:
        return v
    if v is None or (isinstance(v, float) and v != v):
        return None
    return round(float(v), dec)


def home_round_half_up(v, dec):
    """Round like JS Number.prototype.toFixed(dec): half up (away from zero) on the exact binary
    value. -0.0 is stored as 0.0."""
    from decimal import Decimal, ROUND_HALF_UP
    if v is None or (isinstance(v, float) and v != v):
        return None
    return float(Decimal(float(v)).quantize(Decimal(1).scaleb(-dec), rounding=ROUND_HALF_UP)) + 0.0


def home_display_round(col, v, dec):
    """The stored value of a Home stat cell: the Explorer's displayed value (see HOME_PLAYER_X100)."""
    if v is None or (isinstance(v, float) and v != v):
        return None
    if col in HOME_PLAYER_X100:      # JS: (v*100).toFixed(1) -> back to a fraction, dec decimals
        return round(home_round_half_up(float(v) * 100, dec - 2) / 100, dec) + 0.0
    return home_round_half_up(v, dec)


def build_home_players(records):
    """records: explorer rows (dicts with at least the source columns) ->
    (t1 payload, t2 payload), both columnar, source order kept; no-tier rows dropped."""
    spec = home_player_spec()
    cols = [c for c, *_ in spec]
    rnd = lambda col, v, dec: home_display_round(col, v, dec) if col in HOME_PLAYER_HALF_UP else _home_round(v, dec)
    row = lambda r: [rnd(col, r[src], dec) for col, src, dec in spec]
    t1 = [row(r) for r in records if r["percentile_tier"] == HOME_TIER1]
    t2 = [row(r) for r in records if r["percentile_tier"] == HOME_TIER2]
    return {"columns": cols, "rows": t1}, {"columns": list(cols), "rows": t2}


def explorer_records(compact):
    """A compact explorer file's {"columns", "rows"} -> list of row dicts."""
    cols = compact["columns"]
    return [dict(zip(cols, r)) for r in compact["rows"]]


def write_home_players(season, paths, explorer_path):
    import json
    from pipeline import guard, row_invariants
    source = json.loads(explorer_path.read_text())
    t1, t2 = build_home_players(explorer_records(source))
    out = {}
    for kind, payload in (("t1", t1), ("t2", t2)):
        p = paths.json_file("data", f"home_players_{kind}_{season}.json")
        guard.write_text(p, json.dumps(payload, separators=(',', ':'), allow_nan=False), season=season)
        out[kind] = json.loads(p.read_text())
    row_invariants.check_home_players(out["t1"], out["t2"], source)   # BLOCKING
    print(f"  home_players_t1_{season}.json — {len(t1['rows']):,} players; "
          f"home_players_t2_{season}.json — {len(t2['rows']):,}; invariants PASS")


def run(year, paths, legacy_explorer=False):
    season = year   # the original's loops reuse the name `year`

    print("Loading player profiles dataset...")
    df = pd.read_csv(paths.stage_file("player_profiles", season), low_memory=False)
    print(f"  {len(df):,} rows, {len(df.columns):,} columns")

    # ============================================================
    # PART 1 — LAYER 1: ROSTER FILES
    # ============================================================

    print("\n--- PART 1: Layer 1 Roster Files ---")

    roster_cols = get_roster_cols(df.columns)
    df_roster = clean_for_json(df[roster_cols + ['team', 'year']].copy())

    years = sorted(df['year'].unique())
    for year in years:
        yr_df = df_roster[df_roster['year'] == year].drop(columns=['year'])
        roster_dict = {}

        for team, team_df in yr_df.groupby('team'):
            # Sort by mpg_tier order then minutes_per_game desc
            tier_order = {
                'Core Player (26+ MPG)': 0,
                'Primary Rotation (18\u201326 MPG)': 1,
                'Bench Rotation (10\u201318 MPG)': 2,
                'Fringe Rotation (5\u201310 MPG)': 3,
                'End of Bench (0\u20135 MPG)': 4,
            }
            team_df = team_df.copy()
            team_df['_tier_sort'] = team_df['mpg_tier'].map(tier_order).fillna(5)
            team_df = team_df.sort_values(['_tier_sort', 'minutes_per_game'],
                                           ascending=[True, False])
            team_df = team_df.drop(columns=['_tier_sort'])
            roster_dict[team] = team_df.to_dict(orient='records')

        filepath = write_json(paths.json_file("player_data", "layer1_rosters", f'rosters_{year}.json'),
                              roster_dict, season)

        size_kb = os.path.getsize(filepath) / 1024
        print(f"  rosters_{year}.json — {yr_df['team'].nunique()} teams, {size_kb:.0f} KB")

    # ============================================================
    # PART 2 — LAYER 2: EXPLORER FILES
    # ============================================================

    print("\n--- PART 2: Layer 2 Explorer Files ---")

    explorer_cols = get_explorer_cols(df.columns)
    df_explorer = clean_for_json(df[explorer_cols].copy())

    for year in years:
        yr_df = df_explorer[df_explorer['year'] == year]
        records = yr_df.to_dict(orient='records')
        explorer_path = paths.json_file("player_data", "layer2_explorer", f'players_{year}.json')

        if legacy_explorer:
            filepath = write_json(explorer_path, records, season)
        else:
            # PHASE 4a: compact columnar file — the kept columns of the same records.
            filepath = write_columnar(explorer_path, records,
                                      get_compact_explorer_cols(df_explorer.columns), season)

        size_kb = os.path.getsize(filepath) / 1024
        print(f"  players_{year}.json — {len(records):,} players, {size_kb:.0f} KB"
              f"{' (legacy full format)' if legacy_explorer else ' (compact)'}")

        # Home page files (current season only; frozen rebuilds are unchanged). Built from
        # the explorer file just written — exactly what the site reads — then checked.
        if season == config.CURRENT_SEASON and not legacy_explorer:
            write_home_players(season, paths, explorer_path)

    # ============================================================
    # PART 4 — LAYER 3: POSITIONAL AVERAGES (this season's slice)
    # ============================================================

    print("\n--- PART 4: Layer 3 Positional Averages ---")

    # Only use Tier 1 players for benchmark calculations
    df_t1 = df[df['percentile_tier'] == 'Tier 1'].copy()

    team_positional = {}   # team averages only
    benchmarks_out  = {}   # benchmarks separate — national/conf/power/mid

    for year in years:
        year_str = str(year)
        team_positional[year_str] = {}
        benchmarks_out[year_str]  = {}

        yr_df = df[df['year'] == year].copy()
        yr_t1 = df_t1[df_t1['year'] == year].copy()

        # --- BENCHMARKS (Tier 1 only, stored separately) ---
        for pos in ['Guard', 'Wing', 'Big']:
            pos_t1 = yr_t1[yr_t1['position'] == pos]
            if pos_t1.empty:
                continue

            nat_avg   = {}
            pow_avg   = {}
            mid_avg   = {}
            conf_avgs = {}

            for stat in POSITIONAL_STATS:
                if stat not in pos_t1.columns:
                    continue
                vals = pos_t1[stat].dropna()
                nat_avg[stat] = round(float(vals.mean()), 4) if len(vals) > 0 else None

                pow_vals = pos_t1[pos_t1['power_mid'] == 'Power'][stat].dropna()
                pow_avg[stat] = round(float(pow_vals.mean()), 4) if len(pow_vals) > 0 else None

                mid_vals = pos_t1[pos_t1['power_mid'] == 'Mid-Major'][stat].dropna()
                mid_avg[stat] = round(float(mid_vals.mean()), 4) if len(mid_vals) > 0 else None

            for conf in pos_t1['conference'].unique():
                conf_pos = pos_t1[pos_t1['conference'] == conf]
                conf_avgs[conf] = {}
                for stat in POSITIONAL_STATS:
                    if stat not in conf_pos.columns:
                        continue
                    vals = conf_pos[stat].dropna()
                    conf_avgs[conf][stat] = round(float(vals.mean()), 4) if len(vals) > 0 else None

            benchmarks_out[year_str][pos] = {
                'national':   nat_avg,
                'power':      pow_avg,
                'mid_major':  mid_avg,
                'conference': conf_avgs,
            }

        # --- TEAM AVERAGES (minutes-weighted, all players) ---
        for team, team_df in yr_df.groupby('team'):
            team_positional[year_str][team] = {}

            for pos in ['Guard', 'Wing', 'Big']:
                pos_df = team_df[team_df['position'] == pos].copy()
                if pos_df.empty:
                    team_positional[year_str][team][pos] = None
                    continue

                pos_df    = pos_df.dropna(subset=['minutes_played'])
                total_min = pos_df['minutes_played'].sum()

                if total_min == 0:
                    team_positional[year_str][team][pos] = None
                    continue

                team_pos_avgs = {}
                for stat in POSITIONAL_STATS:
                    if stat not in pos_df.columns:
                        continue
                    stat_vals = pos_df[stat].fillna(0)
                    weighted  = (stat_vals * pos_df['minutes_played']).sum() / total_min
                    team_pos_avgs[stat] = round(float(weighted), 4)

                team_pos_avgs['player_count']   = len(pos_df)
                team_pos_avgs['total_minutes']  = round(float(total_min), 1)

                team_positional[year_str][team][pos] = team_pos_avgs

    # ONE-SEASON PORT: this season's slice of team_positional.json and
    # positional_benchmarks.json, saved as fragments; pipeline.assemble_json merges the
    # seasons in year order and applies the NaN scrub, as the original's single write did.
    write_fragment(paths.json_fragment(season, "team_positional.json"), team_positional, season)
    write_fragment(paths.json_fragment(season, "positional_benchmarks.json"), benchmarks_out, season)
    print(f"  {season}: positional fragments written")


if __name__ == "__main__":
    legacy = "--legacy-explorer" in sys.argv
    if legacy:
        sys.argv.remove("--legacy-explorer")
    stage_main(lambda year, paths: run(year, paths, legacy_explorer=legacy), __doc__)

"""
Row-count invariants — BLOCKING checks after every fetch and every merge (Phase 5).
------------------------------------------------------------------------------------
Why: on the first live 2026-27 fetch, t04's inner join merged 0 rows without raising
(Torvik had added a 🎯 link to the shooting-splits team names, so no key matched), and
the run carried on. Row counts must never silently collapse again.

What is checked (all raise RowCountError, which stops the run):

    1. NOT ZERO        every checked file has at least one row.
    2. JOIN RETENTION  a join keeps nearly every row it should:
                         t04 inner join  >= 98% of the smaller input
                         p105 team join  >= 98% of player rows matched to a team
                       (every frozen season is 100%; this catches a key mismatch even
                       on a first run that has no history to compare against)
    3. ROW-PRESERVING  stages that must not add or drop rows keep the count exactly:
                         t04 -> t05 -> t06 (teams), p102 -> p105 -> p105C -> p106 (players)
    4. NO SHARP DROP   versus the previous SUCCESSFUL run of the same season, a count may
                       grow freely (early season: ~280 teams -> 365 as teams tip off)
                       but may not fall by more than MAX_DROP. Counts are recorded only
                       when a run completes, so a failed run never becomes the baseline.

There is deliberately no "equals an expected constant" check.
"""

import json
from pathlib import Path

import pandas as pd

from pipeline import guard

MAX_DROP = 0.10            # a count may fall at most 10% vs the previous successful run
MIN_JOIN_RETENTION = 0.98  # frozen seasons: 1.000 for every join


class RowCountError(RuntimeError):
    pass


def _rows(path, header=True):
    path = Path(path)
    if not path.exists():
        raise RowCountError(f"expected output is missing: {path}")
    return len(pd.read_csv(path, header=0 if header else None, usecols=[0], low_memory=False))


# ---------------------------------------------------------------------------
# What each step produces
# ---------------------------------------------------------------------------

def _fetch_counts(year, paths):
    return {
        "raw_team_tables": _rows(paths.raw_team_tables(year)),
        "raw_shooting_splits": _rows(paths.raw_shooting_splits(year)),
        "raw_player_stats": _rows(paths.raw_player(year), header=False),
    }


STAGE_OUTPUTS = {
    "t02_clean_shooting_splits": "team_shooting_splits",
    "t02_clean_team_stats": "team_stats_full_season",
    "t04_merge_master_team": "master_team",
    "t05_feature_engineering": "master_team_fe",
    "t06_team_profiles": "team_profiles",
    "p102_clean_player_stats": "player_stats",
    "p105_feature_engineering": "player_fe",
    "p105c_column_trim": "player_trimmed",
    "p106_player_profiles": "player_profiles",
}

# stage output -> the earlier output whose row count it must equal exactly
ROW_PRESERVING = {
    "master_team_fe": "master_team",
    "team_profiles": "master_team_fe",
    "player_fe": "player_stats",
    "player_trimmed": "player_fe",
    "player_profiles": "player_trimmed",
}


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------

def _check_join_retention(step, year, paths, counts):
    if step == "t04_merge_master_team":
        smaller = min(counts["team_stats_full_season"], counts["team_shooting_splits"])
        kept = counts["master_team"]
        if smaller and kept / smaller < MIN_JOIN_RETENTION:
            raise RowCountError(
                f"{year} t04: inner join kept {kept} of {smaller} rows "
                f"(team_stats={counts['team_stats_full_season']}, "
                f"shooting_splits={counts['team_shooting_splits']}) — team keys no longer match?"
            )
    if step == "p105_feature_engineering":
        fe = pd.read_csv(paths.stage_file("player_fe", year), usecols=["full_season_games"])
        matched = fe["full_season_games"].notna().mean() if len(fe) else 0.0
        if matched < MIN_JOIN_RETENTION:
            raise RowCountError(
                f"{year} p105: only {matched:.1%} of player rows matched a team in the team "
                f"profiles (left join on team+year) — team keys no longer match?"
            )


def check_after(step, year, paths, counts, previous):
    """Run the invariants for `step`. `counts` (this run so far) is updated in place.
    `previous` is the last successful run's counts for this season (or {})."""
    if step == "fetch_current":
        new = _fetch_counts(year, paths)
    elif step in STAGE_OUTPUTS:
        key = STAGE_OUTPUTS[step]
        new = {key: _rows(paths.stage_file(key, year))}
    else:
        return {}
    counts.update(new)

    for label, n in new.items():
        if n == 0:
            raise RowCountError(f"{year} {step}: {label} has 0 rows")
        before = previous.get(label)
        if before and n < before * (1 - MAX_DROP):
            raise RowCountError(
                f"{year} {step}: {label} fell from {before} (previous successful run) to {n} "
                f"(> {MAX_DROP:.0%} drop)"
            )
        must_equal = ROW_PRESERVING.get(label)
        if must_equal and must_equal in counts and n != counts[must_equal]:
            raise RowCountError(
                f"{year} {step}: {label} has {n} rows but {must_equal} had {counts[must_equal]} "
                f"— this stage must not add or drop rows"
            )

    _check_join_retention(step, year, paths, counts)
    return new


# ---------------------------------------------------------------------------
# Previous-successful-run baseline (lives next to the run reports, in the out root)
# ---------------------------------------------------------------------------

def history_file(paths, year):
    return Path(paths.out_root) / "run_state" / f"row_counts_{year}.json"


def load_previous(paths, year):
    f = history_file(paths, year)
    if not f.exists():
        return {}
    return json.loads(f.read_text()).get("counts", {})


def record_success(paths, year, counts, finished):
    payload = {"year": year, "finished": finished, "counts": counts}
    return guard.write_text(history_file(paths, year), json.dumps(payload, indent=2), season=None)


# ---------------------------------------------------------------------------
# Home page files (current season): home_teams_{Y}, home_players_t1_{Y}, home_players_t2_{Y}
# BLOCKING: t07 / p107 call these right after writing the files; pipeline.dev.
# make_home_test_files and pipeline/tests/test_home_files.py call them too.
# Column lists come from t07 / p107 (imported lazily: those stages import this module).
# ---------------------------------------------------------------------------

class HomeFileError(RowCountError):
    pass


# Zone-sum rule (rim_att_pg + midrange_att_pg <= two_att_pg + 0.15, a null zone counted as 0):
# BLOCKING per row for the current season and every season not listed here (2026 included).
# For the frozen seasons below it is not pass/fail per row: the number of rows over the limit
# (Tier 1 + Tier 2) must EQUAL the pinned count, more or fewer stops that season.
# These are SOURCE DATA-QUALITY COUNTS (older shot-location data logs some threes as long twos,
# so a player's zone attempts exceed his box-score 2PA), measured from the frozen sources on
# 2026-12-09. They are NOT a tolerance: the 0.15 limit is the same in every season.
HOME_ZONE_SUM_PINNED_FAILURES = {2016: 42, 2017: 21, 2018: 19, 2019: 14, 2020: 19,
                                 2021: 4, 2022: 36, 2023: 3, 2024: 5, 2025: 1}


def home_zone_sum_over(cols, row):
    """True when a Home player row's rim + mid attempts exceed its 2PA by more than 0.15."""
    at = lambda c: row[cols.index(c)]
    return (at("rim_att_pg") or 0) + (at("midrange_att_pg") or 0) > (at("two_att_pg") or 0) + 0.15 + 1e-9


def home_zone_sum_failures(t1, t2):
    """Rows (Tier 1 + Tier 2) over the zone-sum limit."""
    return sum(home_zone_sum_over(f["columns"], r) for f in (t1, t2) for r in f["rows"])


def _home_fail(msg):
    raise HomeFileError(msg)


def _check_cells(label, row, src, spec, pct_cols, computed=None):
    """Every cell equals its source cell within the rounding used; pct in [0,1]; finite.
    A "computed" team cell (t07.HOME_TEAM_COMPUTED) is compared with computed[column]."""
    for j, (col, src_col, dec, *tr) in enumerate(spec):
        if tr and tr[0] == "computed":
            v, s = row[j], computed[col]
            tr = ["same"]
        else:
            v, s = row[j], src.get(src_col)
        if dec is None:
            if v != s:
                _home_fail(f"{label} {col}: {v!r} != source {src_col} {s!r}")
            continue
        if s is None or (isinstance(s, float) and s != s):
            if v is not None:
                _home_fail(f"{label} {col}: {v!r} but source {src_col} is null")
            continue
        if not isinstance(v, (int, float)) or isinstance(v, bool) or v != v or v in (float("inf"), float("-inf")):
            _home_fail(f"{label} {col}: {v!r} is not a finite number (source {s!r})")
        want = 1 - float(s) if (tr and tr[0] == "one_minus") else float(s)
        if abs(v - want) > 0.5 * 10 ** -dec + 1e-9:
            _home_fail(f"{label} {col}: {v!r} vs source {src_col} {s!r} (beyond {dec}-decimal rounding)")
        if col in pct_cols and not 0 <= v <= 1:
            _home_fail(f"{label} {col}: percentile {v!r} outside [0, 1]")


def check_home_teams(home, source_records):
    """home: parsed home_teams payload; source_records: parsed cbb_{Y}.json (list of dicts)."""
    from pipeline.team import t07_convert_team_json as t07
    if home.get("columns") != t07.home_team_columns():
        _home_fail(f"home_teams columns != t07.home_team_columns(): {home.get('columns')[:6]}...")
    rows = home["rows"]
    if not rows or len(rows) != len(source_records):
        _home_fail(f"home_teams has {len(rows)} rows, source cbb file has {len(source_records)}")
    spec = t07.home_team_spec()
    pct_cols = {f"{s}_pct" for s in t07.HOME_TEAM_STATS}
    comp = t07.home_team_computed(source_records)
    cols = home["columns"]
    for i, (row, src, cr) in enumerate(zip(rows, source_records, comp)):
        label = f"home_teams row {i} ({src.get('team_name')})"
        if len(row) != len(spec):
            _home_fail(f"home_teams row {i} has {len(row)} cells, expected {len(spec)}")
        _check_cells(label, row, src, spec, pct_cols, cr)
        # pin: every stat cell is exactly the Team Profile's displayed value (t07 display rounding)
        for j, (col, src_col, dec, tr) in enumerate(spec):
            if dec is None or col in pct_cols:
                continue
            want = t07.home_team_cell(col, src_col, dec, tr, src, cr)
            if row[j] != want:
                _home_fail(f"{label} {col}: {row[j]!r} != Team Profile display rounding ({want!r})")
    _check_home_net(rows, cols, source_records)
    return len(rows)


def _check_home_net(rows, cols, source_records):
    """Net ORB% (t07.HOME_TEAM_COMPUTED): equals orb_rate_off - orb_rate_def within 0.0005 for
    every row; its percentile lies in [0, 1], tops out at 1.0 and never falls as Net ORB% rises
    (checked independently of home_rank_pct); blk_pct_off_pct also in [0, 1]."""
    n, p = cols.index("orb_rate_net"), cols.index("orb_rate_net_pct")
    for row, src in zip(rows, source_records):
        label = f"home_teams ({src.get('team_name')})"
        want = float(src["orb_rate_off"]) - float(src["orb_rate_def"])
        if row[n] is None or abs(row[n] - want) > 0.0005 + 1e-9:
            _home_fail(f"{label} orb_rate_net {row[n]!r} != orb_rate_off - orb_rate_def {want!r}")
        for c in ("orb_rate_net_pct", "blk_pct_off_pct"):
            v = row[cols.index(c)]
            if v is None or not 0 <= v <= 1:
                _home_fail(f"{label} {c}: {v!r} outside [0, 1]")
    pairs = sorted((float(s["orb_rate_off"]) - float(s["orb_rate_def"]), r[p])
                   for r, s in zip(rows, source_records))
    if any(b[1] < a[1] - 1e-9 for a, b in zip(pairs, pairs[1:])):
        _home_fail("orb_rate_net_pct falls while Net ORB% rises (not a higher-is-better percentile)")
    if rows and abs(pairs[-1][1] - 1.0) > 1e-9:
        _home_fail(f"orb_rate_net_pct of the best Net ORB% is {pairs[-1][1]!r}, not 1.0")


def check_home_players(t1, t2, source_compact, year=None):
    """t1 / t2: parsed home player payloads; source_compact: parsed explorer players_{Y}.json.
    Tier 1 rows -> t1, Tier 2 rows -> t2 (same order as the source), no-tier rows -> neither.
    year: the season (None = the current season's rules); selects the zone-sum rule."""
    from pipeline.player import p107_convert_player_json as p107
    want_cols = p107.home_player_columns()
    for name, f in (("home_players_t1", t1), ("home_players_t2", t2)):
        if f.get("columns") != want_cols:
            _home_fail(f"{name} columns != p107.home_player_columns()")
    src = [dict(zip(source_compact["columns"], r)) for r in source_compact["rows"]]
    src_t1 = [r for r in src if r["percentile_tier"] == p107.HOME_TIER1]
    src_t2 = [r for r in src if r["percentile_tier"] == p107.HOME_TIER2]
    no_tier = [r for r in src if r["percentile_tier"] not in (p107.HOME_TIER1, p107.HOME_TIER2)]
    if len(t1["rows"]) != len(src_t1):
        _home_fail(f"home_players_t1 has {len(t1['rows'])} rows, source Tier 1 count is {len(src_t1)}")
    if len(t2["rows"]) != len(src_t2):
        _home_fail(f"home_players_t2 has {len(t2['rows'])} rows, source Tier 2 count is {len(src_t2)}")
    if not t1["rows"] and not t2["rows"]:
        _home_fail("home player files are both empty")
    spec = p107.home_player_spec()
    pct_cols = {f"{s}_pct" for s in list(p107.HOME_PLAYER_STATS) + list(p107.HOME_PLAYER_ZONES)
                if s not in p107.HOME_PLAYER_NO_PCT}
    for name, f, srows in (("home_players_t1", t1, src_t1), ("home_players_t2", t2, src_t2)):
        for i, (row, s) in enumerate(zip(f["rows"], srows)):   # same rows, same order as the source
            if len(row) != len(spec):
                _home_fail(f"{name} row {i} has {len(row)} cells, expected {len(spec)}")
            _check_cells(f"{name} row {i} ({s.get('name')}, {s.get('team')})", row, s, spec, pct_cols)
    # partition: every tiered source row (player_id, team) in exactly one file; no-tier rows in neither
    key = lambda pid, team: (pid, team)
    k1 = [key(r[0], r[2]) for r in t1["rows"]]
    k2 = [key(r[0], r[2]) for r in t2["rows"]]
    tiered = sorted(key(r["player_id"], r["team"]) for r in src_t1 + src_t2)
    if sorted(k1 + k2) != tiered:
        _home_fail("home player files are not exactly the source's tiered rows, each once")
    leaked = set(k1 + k2) & {key(r["player_id"], r["team"]) for r in no_tier}
    if leaked:
        _home_fail(f"no-tier rows found in the home player files: {sorted(leaked)[:5]}")
    _check_home_made(t1, t2, src_t1, src_t2, year)
    print(f"  home players: {len(src_t1):,} Tier 1 + {len(src_t2):,} Tier 2; "
          f"{len(no_tier):,} no-tier rows excluded")
    # no player_id in both files. The ONE exception (approved at Gate 1): an id the source flags
    # player_id_collision (same id, two teams in one season — a real player-season pair the
    # site links to one career). Each such id is printed; anything else fails.
    shared = {r[0] for r in t1["rows"]} & {r[0] for r in t2["rows"]}
    collision = {r["player_id"] for r in src if r.get("player_id_collision") is True}
    if shared - collision:
        _home_fail(f"player_id in both home player files: {sorted(shared - collision)[:5]}")
    for pid in sorted(shared):
        print(f"  NOTE: {pid} is in both home player files — source player_id_collision "
              f"(two teams this season), allowed")
    return len(t1["rows"]), len(t2["rows"]), len(no_tier), sorted(shared)


def _check_home_made(t1, t2, src_t1, src_t2, year=None):
    """Makes per game and the zone columns (p107.HOME_PLAYER_MADE, HOME_PLAYER_ZONES): present in
    both files; made / attempts / FGA finite and >= 0 or null; made <= attempts + 0.05; made not
    null when attempts > 0; FGA/G = 2PA/G + 3PA/G within 0.15; rim + mid attempts never above
    2PA/G + 0.15 (one-sided: some two-point attempts have no shot location; a null zone counts
    as 0; per row for the current season and 2026, a pinned count for the frozen seasons in
    HOME_ZONE_SUM_PINNED_FAILURES); and EVERY stat cell equals the Explorer's display rounding
    (p107.home_display_round) exactly, so Home's strings are the Explorer's."""
    from pipeline.player import p107_convert_player_json as p107
    dec ={c: d for c, _, d in p107.home_player_spec()}
    counts = [c for c in p107.HOME_PLAYER_NO_PCT | set(p107.HOME_PLAYER_MADE)]
    zone_cols = [c for c in p107.home_player_columns()
                 if c in p107.HOME_PLAYER_ZONES or c[:-4] in p107.HOME_PLAYER_ZONES]
    for name, f, srows in (("home_players_t1", t1, src_t1), ("home_players_t2", t2, src_t2)):
        cols = f["columns"]
        missing = [c for c in list(p107.HOME_PLAYER_MADE) + zone_cols if c not in cols]
        if missing:
            _home_fail(f"{name} lacks made / zone columns {missing}")
        at = lambda row, c: row[cols.index(c)]
        for i, (row, s) in enumerate(zip(f["rows"], srows)):
            label = f"{name} row {i} ({s.get('name')}, {s.get('team')})"
            for c in counts:
                v = at(row, c)
                if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or v != v
                                      or v in (float("inf"), float("-inf")) or v < 0):
                    _home_fail(f"{label} {c}: {v!r} is not a finite number >= 0")
            fga, two, three = at(row, "fga_pg"), at(row, "two_att_pg"), at(row, "three_att_pg")
            if None in (fga, two, three):
                if (fga, two, three) != (None, None, None):
                    _home_fail(f"{label} fga_pg {fga!r} / two_att_pg {two!r} / three_att_pg {three!r}: partly null")
            elif abs(fga - (two + three)) > 0.15 + 1e-9:
                _home_fail(f"{label} fga_pg {fga!r} != two_att_pg {two!r} + three_att_pg {three!r} (beyond 0.15)")
            if home_zone_sum_over(cols, row) and year not in HOME_ZONE_SUM_PINNED_FAILURES:
                zones = (at(row, "rim_att_pg") or 0) + (at(row, "midrange_att_pg") or 0)
                _home_fail(f"{label} rim_att_pg + midrange_att_pg {zones!r} > two_att_pg {two!r} + 0.15")
            for made, att in p107.HOME_PLAYER_MADE_PAIRS.items():
                m, a = row[cols.index(made)], row[cols.index(att)]
                if m is not None:
                    if isinstance(m, bool) or not isinstance(m, (int, float)) or m != m or m in (float("inf"), float("-inf")) or m < 0:
                        _home_fail(f"{label} {made}: {m!r} is not a finite number >= 0")
                    if a is not None and m > a + 0.05 + 1e-9:
                        _home_fail(f"{label} {made} {m!r} > {att} {a!r} + 0.05")
                elif a is not None and a > 0:
                    _home_fail(f"{label} {made} is null but {att} is {a!r}")
            for c in p107.HOME_PLAYER_HALF_UP:
                v, want = row[cols.index(c)], p107.home_display_round(c, s.get(c), dec[c])
                if v != want:
                    _home_fail(f"{label} {c}: {v!r} != Explorer display rounding of {s.get(c)!r} ({want!r})")
    if year in HOME_ZONE_SUM_PINNED_FAILURES:
        n, want = home_zone_sum_failures(t1, t2), HOME_ZONE_SUM_PINNED_FAILURES[year]
        if n != want:
            _home_fail(f"{year}: {n} rows over the zone-sum limit (rim + mid > 2PA + 0.15), pinned "
                       f"source data-quality count is {want}")


def check_home_dir(year, home_dir, cbb_path, explorer_path):
    """File-level check of the three Home files in home_dir against their source files.
    Also refuses NaN / Infinity literals in the JSON text."""
    import json as _json

    def load(p):
        def bad(tok):
            _home_fail(f"{p}: non-JSON literal {tok}")
        return _json.loads(Path(p).read_text(), parse_constant=bad)

    home_dir = Path(home_dir)
    teams = check_home_teams(load(home_dir / f"home_teams_{year}.json"), load(cbb_path))
    n1, n2, nn, shared = check_home_players(load(home_dir / f"home_players_t1_{year}.json"),
                                            load(home_dir / f"home_players_t2_{year}.json"),
                                            load(explorer_path), year)
    return {"teams": teams, "t1": n1, "t2": n2, "no_tier_excluded": nn, "shared_collision_ids": shared}


def check_home_player_search(payload, source_compact):
    """home_player_search_{Y} (p108): one row per explorer row (Tier 1, Tier 2 and no-tier).
    Columns exactly p108.SEARCH_COLUMNS; row count = the source's player count; non-empty
    player_id / name / team; no duplicate (player_id, team); the (player_id, team) pairs are
    exactly the source's; tier is 0/1/2 and matches percentile_tier; pos is Guard/Wing/Big or
    ""; mpg finite >= 0 or null and equal to the source's 1-decimal display rounding; rows in
    the file's sort order (tier 1, 2, 0, then mpg descending, then name)."""
    from pipeline.player import p107_convert_player_json as p107
    from pipeline.player import p108_convert_player_search_json as p108
    if payload.get("columns") != p108.SEARCH_COLUMNS:
        _home_fail(f"home_player_search columns {payload.get('columns')} != {p108.SEARCH_COLUMNS}")
    rows = payload["rows"]
    src = [dict(zip(source_compact["columns"], r)) for r in source_compact["rows"]]
    if len(rows) != len(src):
        _home_fail(f"home_player_search has {len(rows)} rows, source has {len(src)} players")
    by_key = {(s["player_id"], s["team"]): s for s in src}
    seen = set()
    for i, row in enumerate(rows):
        if len(row) != len(p108.SEARCH_COLUMNS):
            _home_fail(f"home_player_search row {i} has {len(row)} cells")
        pid, name, team, pos, tier, mpg = row
        label = f"home_player_search row {i} ({name!r}, {team!r})"
        for col, v in (("player_id", pid), ("name", name), ("team", team)):
            if not isinstance(v, str) or not v.strip():
                _home_fail(f"{label}: empty {col} {v!r}")
        key = (pid, team)
        if key in seen:
            _home_fail(f"{label}: duplicate (player_id, team) {key}")
        seen.add(key)
        s = by_key.get(key)
        if s is None:
            _home_fail(f"{label}: (player_id, team) {key} is not in the source")
        if name != s["name"]:
            _home_fail(f"{label}: name != source {s['name']!r}")
        if isinstance(tier, bool) or tier not in (0, 1, 2):
            _home_fail(f"{label}: tier {tier!r} is not 0/1/2")
        if tier != p108.search_tier(s.get("percentile_tier")):
            _home_fail(f"{label}: tier {tier!r} does not match percentile_tier {s.get('percentile_tier')!r}")
        if pos not in ("Guard", "Wing", "Big", ""):
            _home_fail(f"{label}: pos {pos!r}")
        if pos != (s.get("position") if s.get("position") in p108.SEARCH_POSITIONS else ""):
            _home_fail(f"{label}: pos {pos!r} != source position {s.get('position')!r}")
        if mpg is not None and (isinstance(mpg, bool) or not isinstance(mpg, (int, float)) or mpg != mpg
                                or mpg in (float("inf"), float("-inf")) or mpg < 0):
            _home_fail(f"{label}: mpg {mpg!r} is not a finite number >= 0")
        if mpg != p107.home_round_half_up(s.get("minutes_per_game"), 1):
            _home_fail(f"{label}: mpg {mpg!r} != source display rounding of {s.get('minutes_per_game')!r}")
    if seen != set(by_key):
        _home_fail("home_player_search (player_id, team) pairs are not exactly the source's")
    keys = [p108.search_sort_key(r) for r in rows]
    if keys != sorted(keys):
        _home_fail("home_player_search rows are not sorted by tier, mpg desc, name")
    return len(rows)


def check_home_search_file(year, home_dir, explorer_path):
    """File-level check of data/home_player_search_{Y}.json (NaN / Infinity literals refused)."""
    import json as _json

    def bad(tok):
        _home_fail(f"home_player_search_{year}.json: non-JSON literal {tok}")
    p = Path(home_dir) / f"home_player_search_{year}.json"
    return check_home_player_search(_json.loads(p.read_text(), parse_constant=bad),
                                    _json.loads(Path(explorer_path).read_text()))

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


def _home_fail(msg):
    raise HomeFileError(msg)


def _check_cells(label, row, src, spec, pct_cols):
    """Every cell equals its source cell within the rounding used; pct in [0,1]; finite."""
    for j, (col, src_col, dec, *tr) in enumerate(spec):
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
    for i, (row, src) in enumerate(zip(rows, source_records)):
        if len(row) != len(spec):
            _home_fail(f"home_teams row {i} has {len(row)} cells, expected {len(spec)}")
        _check_cells(f"home_teams row {i} ({src.get('team_name')})", row, src, spec, pct_cols)
    return len(rows)


def check_home_players(t1, t2, source_compact):
    """t1 / t2: parsed home player payloads; source_compact: parsed explorer players_{Y}.json.
    Tier 1 rows -> t1, Tier 2 rows -> t2 (same order as the source), no-tier rows -> neither."""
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
    pct_cols = {f"{s}_pct" for s in p107.HOME_PLAYER_STATS if s not in p107.HOME_PLAYER_NO_PCT}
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
    _check_home_made(t1, t2, src_t1, src_t2)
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


def _check_home_made(t1, t2, src_t1, src_t2):
    """Makes per game (p107.HOME_PLAYER_MADE): present in both files; finite and >= 0 or null;
    made <= attempts + 0.05; made not null when attempts > 0; and the six made / attempts cells
    equal the Explorer's display rounding (home_round_half_up) exactly, so Home's "M/A" strings
    are the Explorer's."""
    from pipeline.player import p107_convert_player_json as p107
    for name, f, srows in (("home_players_t1", t1, src_t1), ("home_players_t2", t2, src_t2)):
        cols = f["columns"]
        missing = [c for c in p107.HOME_PLAYER_MADE if c not in cols]
        if missing:
            _home_fail(f"{name} lacks made columns {missing}")
        for i, (row, s) in enumerate(zip(f["rows"], srows)):
            label = f"{name} row {i} ({s.get('name')}, {s.get('team')})"
            for made, att in p107.HOME_PLAYER_MADE.items():
                m, a = row[cols.index(made)], row[cols.index(att)]
                if m is not None:
                    if isinstance(m, bool) or not isinstance(m, (int, float)) or m != m or m in (float("inf"), float("-inf")) or m < 0:
                        _home_fail(f"{label} {made}: {m!r} is not a finite number >= 0")
                    if a is not None and m > a + 0.05 + 1e-9:
                        _home_fail(f"{label} {made} {m!r} > {att} {a!r} + 0.05")
                elif a is not None and a > 0:
                    _home_fail(f"{label} {made} is null but {att} is {a!r}")
            for c in p107.HOME_PLAYER_HALF_UP:
                v, want = row[cols.index(c)], p107.home_round_half_up(s.get(c), p107.HOME_MADE_DECIMALS)
                if v != want:
                    _home_fail(f"{label} {c}: {v!r} != Explorer display rounding of {s.get(c)!r} ({want!r})")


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
                                        load(explorer_path))
    return {"teams": teams, "t1": n1, "t2": n2, "no_tier_excluded": nn, "shared_collision_ids": shared}

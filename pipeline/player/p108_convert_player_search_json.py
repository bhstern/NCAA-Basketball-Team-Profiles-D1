"""
p108 — Home page player search index (one season)
-------------------------------------------------
Writes data/home_player_search_{Y}.json: one row for EVERY player in the season's explorer
file (Tier 1, Tier 2 and no-tier), so the Home player search can find players the Home
tables do not show. Built from the explorer file p107 wrote (exactly what the site reads),
then checked by the blocking invariant row_invariants.check_home_player_search.

Columnar {"columns": [...], "rows": [[...], ...]} like the other Home files:
    player_id, name, team   as in the explorer file
    pos                     Guard / Wing / Big, or "" when the source has no position
    tier                    1 (Tier 1), 2 (Tier 2) or 0 (no tier)
    mpg                     minutes per game, 1 decimal (half up, like the Explorer's
                            toFixed(1)); used only to rank search results
Rows sorted by tier (1, 2, 0), then mpg descending, then name (then team, player_id, so
the order is fully deterministic).

Current season: run alone like p107 / t07 (writes into the _rebuild sandbox through the
guard). Frozen seasons: pipeline.dev.build_home_past_seasons calls build_player_search()
and writes data/home_player_search_{Y}.json itself (the guard refuses frozen years).

Usage:
    python -m pipeline.player.p108_convert_player_search_json --year 2027
"""

import json

from pipeline import config
from pipeline.player.p107_convert_player_json import HOME_TIER1, HOME_TIER2, home_round_half_up
from pipeline.stage import stage_main

SEARCH_COLUMNS = ["player_id", "name", "team", "pos", "tier", "mpg"]
SEARCH_POSITIONS = ("Guard", "Wing", "Big")
SEARCH_TIER = {HOME_TIER1: 1, HOME_TIER2: 2}          # anything else -> 0
SEARCH_TIER_ORDER = {1: 0, 2: 1, 0: 2}                 # sort: Tier 1, Tier 2, no tier


def search_tier(percentile_tier):
    return SEARCH_TIER.get(percentile_tier, 0)


def search_sort_key(row):
    """row: [player_id, name, team, pos, tier, mpg] -> the file's sort key."""
    pid, name, team, _, tier, mpg = row
    return (SEARCH_TIER_ORDER[tier], -(mpg if mpg is not None else -1.0), name, team, pid)


def build_player_search(compact):
    """A compact explorer file {"columns", "rows"} -> the columnar search payload."""
    cols = compact["columns"]
    rows = []
    for r in compact["rows"]:
        s = dict(zip(cols, r))
        pos = s.get("position")
        rows.append([s["player_id"], s["name"], s["team"],
                     pos if pos in SEARCH_POSITIONS else "",
                     search_tier(s.get("percentile_tier")),
                     home_round_half_up(s.get("minutes_per_game"), 1)])
    rows.sort(key=search_sort_key)
    return {"columns": list(SEARCH_COLUMNS), "rows": rows}


def search_text(payload):
    return json.dumps(payload, separators=(",", ":"), allow_nan=False)


def run(year, paths):
    from pipeline import guard, row_invariants
    if year != config.CURRENT_SEASON:
        raise SystemExit(f"p108 writes the current season ({config.CURRENT_SEASON}) only; frozen seasons: "
                         f"python -m pipeline.dev.build_home_past_seasons --year {year}")
    explorer_path = paths.json_file("player_data", "layer2_explorer", f"players_{year}.json")
    source = json.loads(explorer_path.read_text())
    payload = build_player_search(source)
    out = paths.json_file("data", f"home_player_search_{year}.json")
    guard.write_text(out, search_text(payload), season=year)
    row_invariants.check_home_player_search(json.loads(out.read_text()), source)   # BLOCKING
    print(f"  home_player_search_{year}.json — {len(payload['rows']):,} players, invariants PASS")
    return out


def run_stage(year, paths):
    """pipeline.run_pipeline stage (right after p107): the search index exists for the current
    season only, exactly like p107's Home files, so a frozen-season reproduction skips it
    (nothing written, nothing refused). A failure, including the blocking invariant, raises and
    stops the run before anything can be published."""
    if year != config.CURRENT_SEASON:
        print(f"  home_player_search: current season ({config.CURRENT_SEASON}) only; {year} skipped")
        return None
    return run(year, paths)


if __name__ == "__main__":
    stage_main(run, __doc__)

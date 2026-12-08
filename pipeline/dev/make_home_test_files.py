"""
Dev only — Home page test files for a FULL past season (default 2025-26).
-------------------------------------------------------------------------
The pipeline writes the Home files for the current season only, which early in a season
is thin (few Tier 1 players). This projects the PUBLISHED, frozen files of a past season
into the same three Home files, with the SAME column constants and rounding as t07/p107:

    reads   data/cbb_{Y}.json                                    (frozen, read-only)
            player_data/layer2_explorer/players_{Y}.json         (frozen, read-only)
    writes  _test_data/home_teams_{Y}.json
            _test_data/home_players_t1_{Y}.json
            _test_data/home_players_t2_{Y}.json

_test_data/ is git-ignored and is never published. It sits in the repo root so the local
http.server can serve it. Writes go only to _test_data/ (refused anywhere else), with a
plain file write instead of the pipeline guard, because the guard refuses any path naming
a frozen season, and these files are not site data. The same blocking checks the pipeline
runs (pipeline.row_invariants.check_home_dir) are run on the result.

Usage:
    python -m pipeline.dev.make_home_test_files              (2026)
    python -m pipeline.dev.make_home_test_files --year 2025
"""

import argparse
import json

from pipeline import config, row_invariants
from pipeline.player.p107_convert_player_json import (
    build_home_players, explorer_records, home_player_spec)
from pipeline.team.t07_convert_team_json import build_home_teams, home_team_spec

OUT_DIR = config.REPO_ROOT / "_test_data"


def write(name, payload):
    path = (OUT_DIR / name).resolve()
    if path.parent != OUT_DIR.resolve():
        raise SystemExit(f"REFUSED: {path} is outside {OUT_DIR}")
    path.write_text(json.dumps(payload, separators=(",", ":"), allow_nan=False))
    return path


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--year", type=int, default=2026)
    y = ap.parse_args().year
    if y == config.CURRENT_SEASON:
        raise SystemExit(f"{y} is the current season: the pipeline writes its Home files (t07/p107)")
    cbb = config.REPO_ROOT / "data" / f"cbb_{y}.json"
    explorer = config.REPO_ROOT / "player_data" / "layer2_explorer" / f"players_{y}.json"

    team_src = json.loads(cbb.read_text())
    source = json.loads(explorer.read_text())
    if not isinstance(source, dict) or "columns" not in source:
        raise SystemExit(f"{explorer} is not a compact (columnar) explorer file")
    need_t = {src for _, src, *_ in home_team_spec()}
    need_p = {src for _, src, *_ in home_player_spec()} | {"player_id_collision"}
    miss_t = sorted(need_t - set().union(*map(set, team_src)))
    miss_p = sorted(need_p - set(source["columns"]))
    if miss_t or miss_p:
        raise SystemExit(f"STOP: source lacks columns the constants need — {cbb.name}: {miss_t}; "
                         f"{explorer.name}: {miss_p}")
    teams = build_home_teams(team_src)
    t1, t2 = build_home_players(explorer_records(source))

    OUT_DIR.mkdir(exist_ok=True)
    old = OUT_DIR / f"home_players_rest_{y}.json"     # superseded by home_players_t2 (Gate 1)
    if old.exists():
        old.unlink()
        print(f"  removed superseded {old.relative_to(config.REPO_ROOT)}")
    for name, payload in ((f"home_teams_{y}.json", teams), (f"home_players_t1_{y}.json", t1),
                          (f"home_players_t2_{y}.json", t2)):
        p = write(name, payload)
        print(f"  {p.relative_to(config.REPO_ROOT)}  {len(payload['rows']):,} rows  {p.stat().st_size:,} B")
    r = row_invariants.check_home_dir(y, OUT_DIR, cbb, explorer)
    print(f"  invariants PASS: {r}")


if __name__ == "__main__":
    main()

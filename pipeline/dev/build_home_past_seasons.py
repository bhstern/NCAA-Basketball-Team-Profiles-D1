"""
Dev, permanent — Home page files for the FROZEN seasons (2016-2026).
--------------------------------------------------------------------
The pipeline writes the Home files for the current season only (t07 / p107 / p108). This
builds the same files for every frozen season from the PUBLISHED, frozen sources, with the
SAME converter functions, columns, rounding and blocking invariants:

    reads   data/cbb_{Y}.json                                (frozen, read-only)
            player_data/layer2_explorer/players_{Y}.json     (frozen, read-only)
    writes  data/home_teams_{Y}.json
            data/home_players_t1_{Y}.json
            data/home_players_t2_{Y}.json
            data/home_player_search_{Y}.json

Writes: its OWN allowlist, exactly those four files for Y in 2016-2026 (the write guard
refuses every frozen year, so it is not used here). Any other path is refused, the current
season is refused (the pipeline owns it), and nothing under data/cbb_* or player_data/ is
ever written. Each file is written atomically (temp file in data/, then rename).

Before anything is written for a season, the whole season is built in memory and checked
(row_invariants: teams, players with that season's zone-sum rule, search index), parsed back
from the exact text that would be written. A failing season writes nothing and stops the run.
Output is deterministic: the same sources give byte-identical files.

Usage:
    python -m pipeline.dev.build_home_past_seasons --all
    python -m pipeline.dev.build_home_past_seasons --year 2019 [--year 2024 ...]
    python -m pipeline.dev.build_home_past_seasons --all --check-only   (write nothing; compare)
"""

import argparse
import gzip
import json
import os
import sys
from pathlib import Path

from pipeline import config, row_invariants
from pipeline.player.p107_convert_player_json import build_home_players, explorer_records
from pipeline.player.p108_convert_player_search_json import build_player_search, search_text
from pipeline.team.t07_convert_team_json import build_home_teams

DATA = config.REPO_ROOT / "data"
EXPLORER = config.REPO_ROOT / "player_data" / "layer2_explorer"
YEARS = sorted(config.FROZEN_SEASONS)                    # 2016-2026
KINDS = ("home_teams_{Y}.json", "home_players_t1_{Y}.json", "home_players_t2_{Y}.json",
         "home_player_search_{Y}.json")


class BuildRefused(PermissionError):
    pass


def season_names(year):
    return [k.replace("{Y}", str(year)) for k in KINDS]


def allowlist(data_dir=DATA):
    return {(Path(data_dir) / n).resolve() for y in YEARS for n in season_names(y)}


def _text(payload):
    return json.dumps(payload, separators=(",", ":"), allow_nan=False)


def _parse(text, name):
    def bad(tok):
        raise row_invariants.HomeFileError(f"{name}: non-JSON literal {tok}")
    return json.loads(text, parse_constant=bad)


def build_season(year):
    """Build and check one frozen season in memory -> {file name: text}. Raises on any failure."""
    if year not in YEARS:
        raise BuildRefused(f"{year} is not a frozen season {YEARS[0]}-{YEARS[-1]} "
                           f"(the current season {config.CURRENT_SEASON} is written by the pipeline)")
    cbb = json.loads((DATA / f"cbb_{year}.json").read_text())
    explorer = json.loads((EXPLORER / f"players_{year}.json").read_text())
    t1, t2 = build_home_players(explorer_records(explorer))
    names = season_names(year)
    texts = dict(zip(names, (_text(build_home_teams(cbb)), _text(t1), _text(t2),
                             search_text(build_player_search(explorer)))))
    parsed = {n: _parse(t, n) for n, t in texts.items()}
    # BLOCKING, on exactly what would be written
    teams = row_invariants.check_home_teams(parsed[names[0]], cbb)
    n1, n2, nn, shared = row_invariants.check_home_players(parsed[names[1]], parsed[names[2]],
                                                           explorer, year)
    ns = row_invariants.check_home_player_search(parsed[names[3]], explorer)
    stats = {"teams": teams, "t1": n1, "t2": n2, "no_tier": nn, "search": ns,
             "shared_collision_ids": shared,
             "zone_sum_over": row_invariants.home_zone_sum_failures(parsed[names[1]], parsed[names[2]])}
    return texts, stats


def safe_write(path, text, data_dir=DATA):
    """Atomic write of one allowlisted file; anything else is refused."""
    path = Path(path)
    resolved = path.resolve()
    if resolved not in allowlist(data_dir):
        raise BuildRefused(f"refused: {path} is not one of the past-season Home files")
    tmp = resolved.with_name(f".{resolved.name}.tmp")
    tmp.write_text(text)
    os.replace(tmp, resolved)
    return resolved


def check_season(year, data_dir=DATA):
    """--check-only for one season: rebuild in memory, compare byte-for-byte with the files on
    disk. -> [(file name, "missing" | "differs")] (empty = up to date)."""
    texts, _ = build_season(year)
    out = []
    for name, text in texts.items():
        p = Path(data_dir) / name
        if not p.exists():
            out.append((name, "missing"))
        elif p.read_bytes() != text.encode():
            out.append((name, "differs"))
    return out


def _years(args):
    years = YEARS if args.all else sorted(set(args.year or []))
    if not years:
        raise BuildRefused("give --all or --year Y")
    for y in years:
        if y == config.CURRENT_SEASON:
            raise BuildRefused(f"{y} is the current season: the pipeline writes its Home files "
                               f"(t07 / p107 / p108)")
        if y not in YEARS:
            raise BuildRefused(f"{y} is not a frozen season {YEARS[0]}-{YEARS[-1]}")
    return years


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--year", type=int, action="append")
    ap.add_argument("--all", action="store_true", help=f"every frozen season {YEARS[0]}-{YEARS[-1]}")
    ap.add_argument("--check-only", action="store_true",
                    help="rebuild in memory and compare with the files on disk; write nothing")
    args = ap.parse_args(argv)
    try:
        years = _years(args)
    except BuildRefused as e:
        ap.error(str(e))
    if args.check_only:
        stale = {}
        for y in years:
            d = check_season(y)
            print(f"  {y}: " + ("up to date" if not d else ", ".join(f"{n} {k}" for n, k in d)))
            if d:
                stale[y] = d
        print("CHECK-ONLY: " + ("all files match a fresh build" if not stale else f"DIFFERENCES in {sorted(stale)}"))
        return 1 if stale else 0
    print(f"{'season':<7}{'teams':>6}{'T1':>7}{'T2':>6}{'no-tier':>8}{'search':>7}{'zone>':>6}"
          f"{'teams gz':>10}{'t1 gz':>10}{'t2 gz':>10}{'search gz':>11}")
    for y in years:
        try:
            texts, st = build_season(y)               # nothing is written unless this passes
        except Exception as e:
            print(f"STOPPED at {y}: {type(e).__name__}: {e}")
            return 1
        gz = [len(gzip.compress(t.encode(), 6, mtime=0)) for t in texts.values()]
        for name, text in texts.items():
            safe_write(DATA / name, text)
        print(f"{y:<7}{st['teams']:>6}{st['t1']:>7}{st['t2']:>6}{st['no_tier']:>8}{st['search']:>7}"
              f"{st['zone_sum_over']:>6}" + "".join(f"{g:>10,}" for g in gz[:3]) + f"{gz[3]:>11,}"
              + (f"  collision ids: {st['shared_collision_ids']}" if st["shared_collision_ids"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())

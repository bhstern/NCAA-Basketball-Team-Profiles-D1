"""
Home page files: data/home_teams_{Y}.json, data/home_players_t1_{Y}.json,
data/home_players_t2_{Y}.json for the current season (written by t07 / p107), and the
git-ignored _test_data/ copies for 2025-26 (pipeline.dev.make_home_test_files), if present.

Runs the blocking invariants (pipeline.row_invariants.check_home_*) on the published files,
proves those checks catch tampering, and spot-checks a few named teams and players with an
independent lookup.
"""

import copy
import json

import pytest

from pipeline import config, row_invariants
from pipeline.player import p107_convert_player_json as p107
from pipeline.row_invariants import HomeFileError
from pipeline.team import t07_convert_team_json as t07

REPO = config.REPO_ROOT
Y = config.CURRENT_SEASON
TEST_DIR = REPO / "_test_data"


def _load(p):
    return json.loads(p.read_text())


def _sources(year):
    return (REPO / "data" / f"cbb_{year}.json",
            REPO / "player_data" / "layer2_explorer" / f"players_{year}.json")


@pytest.fixture(scope="module")
def cur():
    cbb, explorer = _sources(Y)
    return {
        "teams": _load(REPO / "data" / f"home_teams_{Y}.json"),
        "t1": _load(REPO / "data" / f"home_players_t1_{Y}.json"),
        "t2": _load(REPO / "data" / f"home_players_t2_{Y}.json"),
        "cbb": _load(cbb),
        "explorer": _load(explorer),
    }


# ── the blocking invariants on the published current-season files ─────────────────

def test_current_files_pass_all_invariants():
    cbb, explorer = _sources(Y)
    r = row_invariants.check_home_dir(Y, REPO / "data", cbb, explorer)
    assert r["teams"] == len(_load(cbb))
    assert r["t1"] + r["t2"] + r["no_tier_excluded"] == len(_load(explorer)["rows"])


def test_columns_are_the_shared_constants(cur):
    assert cur["teams"]["columns"] == t07.home_team_columns()
    assert cur["t1"]["columns"] == cur["t2"]["columns"] == p107.home_player_columns()
    # no context or rank columns, and no percentile for the attempts-per-game stats
    for c in cur["teams"]["columns"] + cur["t1"]["columns"]:
        assert not c.endswith(("_conf_pct", "_sub_pct", "_rank", "_z"))
    for s in p107.HOME_PLAYER_NO_PCT:
        assert s in cur["t1"]["columns"] and f"{s}_pct" not in cur["t1"]["columns"]


def test_tier_split(cur):
    tier = cur["t1"]["columns"].index("percentile_tier")
    assert {r[tier] for r in cur["t1"]["rows"]} == {"Tier 1"}
    assert {r[tier] for r in cur["t2"]["rows"]} == {"Tier 2"}


# ── the checks catch tampering ─────────────────────────────────────────────────────

def _col(payload, name):
    return payload["columns"].index(name)


def test_checks_catch_a_changed_value(cur):
    bad = copy.deepcopy(cur["teams"])
    bad["rows"][0][_col(bad, "adj_em")] += 0.2
    with pytest.raises(HomeFileError, match="adj_em"):
        row_invariants.check_home_teams(bad, cur["cbb"])


def test_checks_catch_a_percentile_out_of_range(cur):
    bad = copy.deepcopy(cur["teams"])
    bad["rows"][0][_col(bad, "adj_em_pct")] = 1.5
    with pytest.raises(HomeFileError):
        row_invariants.check_home_teams(bad, cur["cbb"])


def test_checks_catch_a_dropped_team_and_a_changed_schema(cur):
    bad = copy.deepcopy(cur["teams"])
    bad["rows"].pop()
    with pytest.raises(HomeFileError, match="rows"):
        row_invariants.check_home_teams(bad, cur["cbb"])
    bad = copy.deepcopy(cur["teams"])
    bad["columns"][-1] = "something_else"
    with pytest.raises(HomeFileError, match="columns"):
        row_invariants.check_home_teams(bad, cur["cbb"])


def test_checks_catch_a_player_in_both_files(cur):
    t1, t2 = copy.deepcopy(cur["t1"]), copy.deepcopy(cur["t2"])
    t1["rows"].append(t2["rows"][0])
    with pytest.raises(HomeFileError):
        row_invariants.check_home_players(t1, t2, cur["explorer"])


def test_checks_catch_a_no_tier_player(cur):
    ex = cur["explorer"]
    src = next(dict(zip(ex["columns"], r)) for r in ex["rows"]
               if r[_col(ex, "percentile_tier")] is None)
    t2 = copy.deepcopy(cur["t2"])
    t2["rows"].append([src.get(c) for c in t2["columns"]])
    with pytest.raises(HomeFileError):
        row_invariants.check_home_players(cur["t1"], t2, cur["explorer"])


def test_no_tier_players_are_in_neither_file(cur):
    ex = cur["explorer"]
    tier, pid, team = _col(ex, "percentile_tier"), _col(ex, "player_id"), _col(ex, "team")
    no_tier = {(r[pid], r[team]) for r in ex["rows"] if r[tier] is None}
    assert no_tier                                                    # 2027 has some today
    in_files = {(r[0], r[2]) for r in cur["t1"]["rows"] + cur["t2"]["rows"]}
    assert not (no_tier & in_files)


def test_checks_catch_a_changed_player_value(cur):
    t1 = copy.deepcopy(cur["t1"])
    t1["rows"][0][_col(t1, "ppg")] += 0.1
    with pytest.raises(HomeFileError, match="ppg"):
        row_invariants.check_home_players(t1, cur["t2"], cur["explorer"])


def test_checks_catch_nan(cur):
    t1 = copy.deepcopy(cur["t1"])
    t1["rows"][0][_col(t1, "bpm")] = float("nan")
    with pytest.raises(HomeFileError, match="finite"):
        row_invariants.check_home_players(t1, cur["t2"], cur["explorer"])


# ── spot checks (independent lookup by name) ─────────────────────────────────────

@pytest.mark.parametrize("team", ["Duke", "Michigan", "Gonzaga"])
def test_team_spot_check(cur, team):
    src = next(r for r in cur["cbb"] if r["team_name"] == team)
    row = dict(zip(cur["teams"]["columns"], next(r for r in cur["teams"]["rows"] if r[0] == team)))
    assert row["full_season_record"] == src["full_season_record"]
    assert row["conference"] == src["conference"] and row["power_mid"] == src["power_mid"]
    assert row["adj_em"] == round(src["adj_em"], 1)
    assert row["adj_em_pct"] == round(src["adj_em_pct"], 3)
    assert row["ppp_residual_def"] == round(src["ppp_residual_def"], 3)
    assert row["exp."] == round(src["exp."], 2)
    # DRB% = the displayed (1 - orb_rate_def); its percentile is orb_rate_def_pct unchanged
    assert row["drb_rate_def"] == round(1 - src["orb_rate_def"], 3)
    assert row["drb_rate_def_pct"] == round(src["orb_rate_def_pct"], 3)


@pytest.mark.parametrize("name,team", [("Jalen Langsy", "South Alabama"),
                                       ("Julius Price", "Stanford"), ("Sam Lewis", "Virginia")])
def test_player_spot_check(cur, name, team):
    ex = cur["explorer"]
    src = next(dict(zip(ex["columns"], r)) for r in ex["rows"]
               if r[_col(ex, "name")] == name and r[_col(ex, "team")] == team)
    f = {"Tier 1": cur["t1"], "Tier 2": cur["t2"]}.get(src["percentile_tier"])
    if f is None:                      # no tier: on Home in neither file
        assert all(r[0] != src["player_id"] or r[2] != team for r in cur["t1"]["rows"] + cur["t2"]["rows"])
        return
    row = dict(zip(f["columns"], next(r for r in f["rows"]
                                      if r[1] == name and r[2] == team)))
    assert row["player_id"] == src["player_id"]
    assert row["games"] == src["games"]
    assert row["ppg"] == round(src["ppg"], 1)
    assert row["three_fg_pct"] == (None if src["three_fg_pct"] is None else round(src["three_fg_pct"], 3))
    assert row["three_fg_pct_pct"] == (None if src["three_fg_pct_pct"] is None
                                       else round(src["three_fg_pct_pct"], 3))
    assert row["three_att_pg"] == p107.home_round_half_up(src["three_att_pg"], 1)
    for made in p107.HOME_PLAYER_MADE:                 # stored makes, never attempts x FG%
        assert row[made] == p107.home_round_half_up(src[made], 1)


# ── makes per game (three_made_pg / two_made_pg / ft_made_pg) ──────────────────────

def test_made_columns_last_and_without_percentiles(cur):
    cols = cur["t1"]["columns"]
    assert cols[-3:] == list(p107.HOME_PLAYER_MADE) == ["three_made_pg", "two_made_pg", "ft_made_pg"]
    for made in p107.HOME_PLAYER_MADE:
        assert f"{made}_pct" not in cols
    # appended: every older column keeps its position
    assert cols[:-3] == [c for c in p107.home_player_columns() if c not in p107.HOME_PLAYER_MADE]


def test_half_up_rounding_matches_js_tofixed():
    # JS: (0.25).toFixed(1)="0.3", (2.25).toFixed(1)="2.3", (1.15).toFixed(1)="1.1" (1.1499...), (2.75)->"2.8"
    assert [p107.home_round_half_up(v, 1) for v in (0.25, 2.25, 1.15, 2.75, 3.2222, 0.0)] == \
        [0.3, 2.3, 1.1, 2.8, 3.2, 0.0]
    assert p107.home_round_half_up(None, 1) is None


def _set(payload, col, i, value):
    payload["rows"][i][_col(payload, col)] = value


def _row_with(payload, pred):
    return next(i for i, r in enumerate(payload["rows"]) if pred(dict(zip(payload["columns"], r))))


def test_checks_catch_makes_above_attempts(cur):
    t1 = copy.deepcopy(cur["t1"])
    i = _row_with(t1, lambda r: r["three_att_pg"] and r["three_att_pg"] > 1)
    _set(t1, "three_made_pg", i, t1["rows"][i][_col(t1, "three_att_pg")] + 0.2)
    with pytest.raises(HomeFileError, match="three_made_pg"):
        row_invariants.check_home_players(t1, cur["t2"], cur["explorer"])


def test_checks_catch_null_makes_with_attempts(cur):
    t1 = copy.deepcopy(cur["t1"])
    i = _row_with(t1, lambda r: r["ft_att_pg"] and r["ft_att_pg"] > 0)
    _set(t1, "ft_made_pg", i, None)
    with pytest.raises(HomeFileError, match="ft_made_pg"):
        row_invariants.check_home_players(t1, cur["t2"], cur["explorer"])


def test_checks_catch_negative_makes(cur):
    t2 = copy.deepcopy(cur["t2"])
    _set(t2, "two_made_pg", 0, -0.1)
    with pytest.raises(HomeFileError, match="two_made_pg"):
        row_invariants.check_home_players(cur["t1"], t2, cur["explorer"])


def test_checks_catch_a_missing_made_column(cur):
    t1, t2 = copy.deepcopy(cur["t1"]), copy.deepcopy(cur["t2"])
    for f in (t1, t2):
        k = _col(f, "ft_made_pg")
        f["columns"].pop(k)
        for r in f["rows"]:
            r.pop(k)
    with pytest.raises(HomeFileError):
        row_invariants.check_home_players(t1, t2, cur["explorer"])


def test_checks_catch_python_tie_rounding(cur):
    # an exact tie (e.g. 1.25) rounded half-to-even (1.2) is within 1-decimal tolerance but is not
    # what the Explorer shows (1.3): the display-rounding check refuses it
    ex = cur["explorer"]
    for tier, kind in (("Tier 1", "t1"), ("Tier 2", "t2")):       # the first tier that has a tie
        srcs = [dict(zip(ex["columns"], r)) for r in ex["rows"] if r[_col(ex, "percentile_tier")] == tier]
        hit = next(((i, c) for i, s in enumerate(srcs) for c in sorted(p107.HOME_PLAYER_HALF_UP)
                    if s[c] is not None and round(s[c], 1) != p107.home_round_half_up(s[c], 1)), None)
        if hit:
            break
    assert hit, "no exact-tie value in either tier (2027 has hundreds today)"
    i, col = hit
    files = {"t1": copy.deepcopy(cur["t1"]), "t2": copy.deepcopy(cur["t2"])}
    _set(files[kind], col, i, round(srcs[i][col], 1))
    with pytest.raises(HomeFileError, match="Explorer display rounding"):
        row_invariants.check_home_players(files["t1"], files["t2"], cur["explorer"])


def test_makes_equal_the_explorer_source(cur):
    ex = cur["explorer"]
    src = {(r[_col(ex, "player_id")], r[_col(ex, "team")]): dict(zip(ex["columns"], r)) for r in ex["rows"]}
    for f in (cur["t1"], cur["t2"]):
        for r in f["rows"]:
            row = dict(zip(f["columns"], r))
            s = src[(row["player_id"], row["team"])]
            for made, att in p107.HOME_PLAYER_MADE.items():
                assert row[made] == p107.home_round_half_up(s[made], 1)
                assert row[att] == p107.home_round_half_up(s[att], 1)


# ── 2025-26 test files (git-ignored; only if made locally) ─────────────────────────

@pytest.mark.skipif(not (TEST_DIR / "home_teams_2026.json").exists(),
                    reason="_test_data/ not built (python -m pipeline.dev.make_home_test_files)")
def test_2026_test_files_pass_all_invariants():
    cbb, explorer = _sources(2026)
    r = row_invariants.check_home_dir(2026, TEST_DIR, cbb, explorer)
    assert (r["teams"], r["t1"], r["t2"], r["no_tier_excluded"]) == (365, 3288, 733, 958)
    # the only ids in both files are the two flagged player_id_collision pairs
    assert r["shared_collision_ids"] == ["AJSMITH_2003-10-15_7e5181", "BRANDONBENJAMIN_2006-10-15_82fd7e"]

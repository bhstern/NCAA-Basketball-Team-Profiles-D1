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
from decimal import Decimal, ROUND_HALF_UP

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


def _js_tofixed(v, d):
    """Independent copy of JS Number.prototype.toFixed(d) as a number (half up, exact binary)."""
    return float(Decimal(float(v)).quantize(Decimal(1).scaleb(-d), rounding=ROUND_HALF_UP))


def _js_pct(v):
    """The value behind JS (v*100).toFixed(1)+'%' as a 0-1 fraction."""
    return round(_js_tofixed(float(v) * 100, 1) / 100, 3)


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
    assert row["adj_em"] == _js_tofixed(src["adj_em"], 1) + 0.0
    assert row["adj_em_pct"] == round(src["adj_em_pct"], 3)
    assert row["ppp_residual_def"] == _js_tofixed(src["ppp_residual_def"], 3) + 0.0
    assert row["exp."] == _js_tofixed(src["exp."], 2)
    assert row["off_rim_fg"] == _js_pct(src["off_rim_fg"])
    # DRB% = the displayed (1 - orb_rate_def); its percentile is orb_rate_def_pct unchanged
    assert row["drb_rate_def"] == _js_pct(1 - src["orb_rate_def"])
    assert row["drb_rate_def_pct"] == round(src["orb_rate_def_pct"], 3)
    # Spec I: own shots blocked (source percentile copied) and Net ORB% = ORB% - opponents' ORB%
    assert row["blk_pct_off"] == _js_pct(src["blk_pct_off"])
    assert row["blk_pct_off_pct"] == round(src["blk_pct_off_pct"], 3)
    assert row["orb_rate_net"] == _js_pct(src["orb_rate_off"] - src["orb_rate_def"])
    better = sum(r["orb_rate_off"] - r["orb_rate_def"] <= src["orb_rate_off"] - src["orb_rate_def"]
                 for r in cur["cbb"])          # no ties among these three teams' values assumed:
    assert abs(row["orb_rate_net_pct"] - better / len(cur["cbb"])) <= 0.5 / len(cur["cbb"]) + 0.0005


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
    assert row["ppg"] == _js_tofixed(src["ppg"], 1)
    assert row["three_fg_pct"] == (None if src["three_fg_pct"] is None else _js_pct(src["three_fg_pct"]))
    assert row["rim_fg_pct"] == (None if src["rim_fg_pct"] is None else _js_pct(src["rim_fg_pct"]))
    assert row["fga_pg"] == _js_tofixed(src["fga_pg"], 1)
    assert row["three_fg_pct_pct"] == (None if src["three_fg_pct_pct"] is None
                                       else round(src["three_fg_pct_pct"], 3))
    assert row["three_att_pg"] == p107.home_round_half_up(src["three_att_pg"], 1)
    for made in p107.HOME_PLAYER_MADE:                 # stored makes, never attempts x FG%
        assert row[made] == p107.home_round_half_up(src[made], 1)


# ── makes per game (three_made_pg / two_made_pg / ft_made_pg) ──────────────────────

ZONE_TAIL = ["fga_pg", "rim_att_pg", "rim_made_pg", "midrange_att_pg", "midrange_made_pg",
             "rim_fg_pct", "rim_fg_pct_pct", "midrange_fg_pct", "midrange_fg_pct_pct"]


def test_made_then_zone_columns_last(cur):
    cols = cur["t1"]["columns"]
    assert list(p107.HOME_PLAYER_MADE) == ["three_made_pg", "two_made_pg", "ft_made_pg"]
    assert cols[-12:] == list(p107.HOME_PLAYER_MADE) + ZONE_TAIL
    for c in list(p107.HOME_PLAYER_MADE) + ["fga_pg", "rim_att_pg", "rim_made_pg",
                                             "midrange_att_pg", "midrange_made_pg"]:
        assert f"{c}_pct" not in cols                  # no percentile for counts
    # appended: every older column keeps its position
    assert cols[:-12] == p107.home_player_columns()[:-12]
    assert "three_made_pg" not in cols[:-12]


def test_team_columns_appended(cur):
    cols = cur["teams"]["columns"]
    assert cols[-4:] == ["blk_pct_off", "blk_pct_off_pct", "orb_rate_net", "orb_rate_net_pct"]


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


def _tie(cur, cols):
    """(file kind, row, column, source rows) of the first value whose Python round() (half to
    even) differs from the Explorer's display rounding."""
    ex, dec = cur["explorer"], {c: d for c, _, d in p107.home_player_spec()}
    for tier, kind in (("Tier 1", "t1"), ("Tier 2", "t2")):
        srcs = [dict(zip(ex["columns"], r)) for r in ex["rows"] if r[_col(ex, "percentile_tier")] == tier]
        for i, s in enumerate(srcs):
            for c in cols:
                if s[c] is not None and round(s[c], dec[c]) != p107.home_display_round(c, s[c], dec[c]):
                    return kind, i, c, srcs
    return None


@pytest.mark.parametrize("cols", [sorted(p107.HOME_PLAYER_HALF_UP - p107.HOME_PLAYER_X100),
                                  sorted(p107.HOME_PLAYER_X100)])
def test_checks_catch_python_tie_rounding(cur, cols):
    # an exact tie (1.25; or 0.3125 shown as a percentage) rounded half-to-even is within the
    # stored decimals' tolerance but is not what the Explorer shows: the display pin refuses it
    hit = _tie(cur, cols)
    assert hit, "no exact-tie value in either tier (2027 has hundreds today)"
    kind, i, col, srcs = hit
    files = {"t1": copy.deepcopy(cur["t1"]), "t2": copy.deepcopy(cur["t2"])}
    dec = {c: d for c, _, d in p107.home_player_spec()}[col]
    _set(files[kind], col, i, round(srcs[i][col], dec))
    with pytest.raises(HomeFileError, match="Explorer display rounding"):
        row_invariants.check_home_players(files["t1"], files["t2"], cur["explorer"])


def test_display_rounding_matches_js():
    # JS (node): (0.3125*100).toFixed(1) = "31.3"; 0.4815*100 is 48.149999... -> "48.1";
    # (-1.25).toFixed(1) = "-1.3"; (-0.04).toFixed(1) = "-0.0" (stored as 0.0)
    assert p107.home_display_round("three_fg_pct", 0.3125, 3) == 0.313
    assert p107.home_display_round("rim_fg_pct", 0.4815, 3) == 0.481
    assert p107.home_display_round("dbpm", -1.25, 1) == -1.3
    assert str(p107.home_display_round("bpm", -0.04, 1)) == "0.0"
    assert p107.home_display_round("ppp_used", 0.5625, 3) == 0.563
    assert p107.home_display_round("rim_fg_pct", None, 3) is None


# ── zone columns (Spec I): the specific invariants, called directly ──────────────────

@pytest.fixture(scope="module")
def zsrc(cur):
    ex = cur["explorer"]
    rows = [dict(zip(ex["columns"], r)) for r in ex["rows"]]
    return ([r for r in rows if r["percentile_tier"] == "Tier 1"],
            [r for r in rows if r["percentile_tier"] == "Tier 2"])


def _zone_check(t1, t2, zsrc):
    row_invariants._check_home_made(t1, t2, *zsrc)


def test_zone_checks_pass_on_the_published_files(cur, zsrc):
    _zone_check(cur["t1"], cur["t2"], zsrc)


def test_zone_checks_catch_makes_above_attempts(cur, zsrc):
    t2 = copy.deepcopy(cur["t2"])
    i = _row_with(t2, lambda r: r["rim_att_pg"] and r["rim_att_pg"] > 1)
    _set(t2, "rim_made_pg", i, t2["rows"][i][_col(t2, "rim_att_pg")] + 0.2)
    with pytest.raises(HomeFileError, match="rim_made_pg .* > rim_att_pg"):
        _zone_check(cur["t1"], t2, zsrc)


def test_zone_checks_catch_null_makes_with_attempts(cur, zsrc):
    t2 = copy.deepcopy(cur["t2"])
    i = _row_with(t2, lambda r: r["midrange_att_pg"] and r["midrange_att_pg"] > 0)
    _set(t2, "midrange_made_pg", i, None)
    with pytest.raises(HomeFileError, match="midrange_made_pg is null"):
        _zone_check(cur["t1"], t2, zsrc)


def test_zone_checks_catch_negative_and_non_finite(cur, zsrc):
    for col, bad in (("fga_pg", -0.1), ("rim_att_pg", float("inf"))):
        t2 = copy.deepcopy(cur["t2"])
        _set(t2, col, 0, bad)
        with pytest.raises(HomeFileError, match=col):
            _zone_check(cur["t1"], t2, zsrc)


def test_zone_checks_catch_fga_not_two_plus_three(cur, zsrc):
    t2 = copy.deepcopy(cur["t2"])
    _set(t2, "fga_pg", 0, t2["rows"][0][_col(t2, "fga_pg")] + 0.3)
    with pytest.raises(HomeFileError, match="fga_pg .* != two_att_pg"):
        _zone_check(cur["t1"], t2, zsrc)


def test_zone_checks_catch_zones_above_two_point_attempts(cur, zsrc):
    t2 = copy.deepcopy(cur["t2"])
    i = _row_with(t2, lambda r: r["two_att_pg"] is not None)
    _set(t2, "rim_att_pg", i, t2["rows"][i][_col(t2, "two_att_pg")] + 0.5)
    with pytest.raises(HomeFileError, match="rim_att_pg \\+ midrange_att_pg"):
        _zone_check(cur["t1"], t2, zsrc)


def test_zone_check_is_one_sided_and_null_counts_as_zero(cur, zsrc):
    # unlocated twos (zones BELOW 2PA) and a null zone pass; source changed alongside so the
    # display pin still holds
    t2, (s1, s2) = copy.deepcopy(cur["t2"]), copy.deepcopy(zsrc)
    i = _row_with(t2, lambda r: r["two_att_pg"] and r["two_att_pg"] > 3)
    for c, v in (("rim_att_pg", 0.0), ("rim_made_pg", 0.0), ("rim_fg_pct", None),
                 ("midrange_att_pg", None), ("midrange_made_pg", None)):
        _set(t2, c, i, v)
        s2[i][c] = v
    row_invariants._check_home_made(cur["t1"], t2, s1, s2)


def test_zone_checks_catch_a_missing_zone_column(cur, zsrc):
    t1, t2 = copy.deepcopy(cur["t1"]), copy.deepcopy(cur["t2"])
    for f in (t1, t2):
        k = _col(f, "midrange_att_pg")
        f["columns"].pop(k)
        for r in f["rows"]:
            r.pop(k)
    with pytest.raises(HomeFileError, match="lacks made / zone columns"):
        _zone_check(t1, t2, zsrc)


def test_zone_values_equal_the_explorer_display(cur):
    ex = cur["explorer"]
    src = {(r[_col(ex, "player_id")], r[_col(ex, "team")]): dict(zip(ex["columns"], r)) for r in ex["rows"]}
    for f in (cur["t1"], cur["t2"]):
        for r in f["rows"]:
            row = dict(zip(f["columns"], r))
            s = src[(row["player_id"], row["team"])]
            for c in ("fga_pg", "rim_att_pg", "rim_made_pg", "midrange_att_pg", "midrange_made_pg"):
                assert row[c] == (None if s[c] is None else _js_tofixed(s[c], 1) + 0.0)
            for c in ("rim_fg_pct", "midrange_fg_pct"):
                assert row[c] == (None if s[c] is None else _js_pct(s[c]))
                assert row[f"{c}_pct"] == (None if s[f"{c}_pct"] is None else round(s[f"{c}_pct"], 3))


# ── team: Net ORB%, own shots blocked, display rounding (Spec I) ──────────────────────

def test_percentile_method_reproduces_the_source(cur):
    # home_rank_pct = t06's pandas rank(pct=True): reproduces the stored percentiles exactly
    # (cbb keeps 4 decimals); lower-is-better stats are 1 - pct
    T = cur["cbb"]
    for stat, lower in (("orb_rate_off", False), ("orb_rate_def", True), ("blk_pct_off", True),
                        ("efg_rate_off", False), ("adj_em", False)):
        p = t07.home_rank_pct([r[stat] for r in T])
        p = [1 - x for x in p] if lower else p
        assert max(abs(round(a, 4) - r[f"{stat}_pct"]) for a, r in zip(p, T)) == 0, stat
    assert t07.home_rank_pct([1, 2, 2, 3, None]) == [0.25, 0.625, 0.625, 1.0, None]


def test_blk_pct_off_percentile_is_higher_is_better(cur):
    T = cur["cbb"]
    least = min(T, key=lambda r: r["blk_pct_off"])
    most = max(T, key=lambda r: r["blk_pct_off"])
    assert least["blk_pct_off_pct"] > 0.95 and most["blk_pct_off_pct"] < 0.05


def test_net_orb_is_off_minus_def(cur):
    c = cur["teams"]["columns"]
    for row, src in zip(cur["teams"]["rows"], cur["cbb"]):
        assert abs(row[c.index("orb_rate_net")] - (src["orb_rate_off"] - src["orb_rate_def"])) <= 0.0005 + 1e-9


def test_checks_catch_a_changed_net_orb(cur):
    bad = copy.deepcopy(cur["teams"])
    bad["rows"][0][_col(bad, "orb_rate_net")] += 0.002
    with pytest.raises(HomeFileError, match="orb_rate_net"):
        row_invariants.check_home_teams(bad, cur["cbb"])


def test_checks_catch_new_team_percentiles_out_of_range(cur):
    for col in ("orb_rate_net_pct", "blk_pct_off_pct"):
        bad = copy.deepcopy(cur["teams"])
        bad["rows"][0][_col(bad, col)] = 1.2
        with pytest.raises(HomeFileError, match=col):
            row_invariants.check_home_teams(bad, cur["cbb"])


def test_net_check_catches_a_reversed_percentile(cur):
    # independent of home_rank_pct: a lower-is-better (reversed) percentile is refused
    bad = copy.deepcopy(cur["teams"])
    p = _col(bad, "orb_rate_net_pct")
    for r in bad["rows"]:
        r[p] = round(1 - r[p], 3)
    with pytest.raises(HomeFileError, match="orb_rate_net_pct"):
        row_invariants._check_home_net(bad["rows"], bad["columns"], cur["cbb"])


def test_team_checks_catch_python_tie_rounding(cur):
    spec = t07.home_team_spec()
    for i, src in enumerate(cur["cbb"]):
        for j, (col, s, dec, tr) in enumerate(spec):
            if tr == "same" and dec is not None and not col.endswith("_pct") and src[s] is not None \
                    and round(src[s], dec) != t07.home_round(src[s], dec, tr, col):
                bad = copy.deepcopy(cur["teams"])
                bad["rows"][i][j] = round(src[s], dec)
                with pytest.raises(HomeFileError, match="Team Profile display rounding"):
                    row_invariants.check_home_teams(bad, cur["cbb"])
                return
    pytest.fail("no exact-tie team value (2027 has dozens today)")


def test_team_row_count_is_the_source_count(cur):
    assert len(cur["teams"]["rows"]) == len(cur["cbb"])


def test_makes_equal_the_explorer_source(cur):
    ex = cur["explorer"]
    src = {(r[_col(ex, "player_id")], r[_col(ex, "team")]): dict(zip(ex["columns"], r)) for r in ex["rows"]}
    for f in (cur["t1"], cur["t2"]):
        for r in f["rows"]:
            row = dict(zip(f["columns"], r))
            s = src[(row["player_id"], row["team"])]
            for made, att in p107.HOME_PLAYER_MADE_PAIRS.items():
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

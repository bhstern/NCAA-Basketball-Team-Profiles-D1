// ── HOME ──────────────────────────────────────────────────────────────────────
// Landing tab. Loads ONLY data/home_teams_{Y}.json (pipeline t07): one row per team, each stat's
// raw value (display precision) + its national percentile `<stat>_pct` (0-1, already oriented
// so higher = better for lower-is-better stats). No cbb_*.json / players files on Home.
// Current season Y = newestSeason() (data/index.json, core.js). Test hook (local dev only):
// ?h_year=2026 reads the git-ignored _test_data/home_*_2026.json; anything that fails to load
// falls back silently to Y.
// Router plug-ins (nav.js): homeRouteParams(p) state -> URL, initHome() lazy init from
// switchTab, homeApplyRoute(params) URL -> state after switchTab (shot-chart pattern).

const HOME_PAGE = 25;
const TDIR_THUMB = 'logos/teams_thumb/';   // 48px copies of TDIR logos (pipeline/dev/make_logo_thumbs.py); Home only
const HOME_ALIASES = {        // typed text -> team_name; each target is checked against the data
  'uconn':'Connecticut', 'unc':'North Carolina', 'pitt':'Pittsburgh', 'nova':'Villanova',
  'zags':'Gonzaga', 'ole miss':'Mississippi', 'cal':'California', 'miami':'Miami FL',
  'nc state':'N.C. State', 'st johns':"St. John's", 'st marys':"Saint Mary's",
  'umass':'Massachusetts', 'uva':'Virginia', 'penn':'Pennsylvania',
};
const HOME_SCOPES = [['all','All'],['power','Power'],['mid','Mid-Major']];

// One filter-state object, shared by the team panel now and the player panel next.
const HOME = {
  year:null,            // season on screen
  testYear:null,        // ?h_year (kept in the URL only while its test data is on screen)
  teams:null,           // team records (rebuilt from the columnar file)
  loading:null,         // in-flight load promise
  wired:false,
  failedYears:new Set(),  // h_year test years that did not load (not retried)
  aliases:{},           // validated HOME_ALIASES
  filter:{scope:'all', conf:''},
  team:{group:'Overall', sort:null, n:HOME_PAGE},
};

// ── column config ────────────────────────────────────────────────────────────
// Formats come from STAT_CATS where the stat has one (so Home shows what Team Profile shows);
// header tooltips come from TIPS; shot labels from SHOT_CATS. Labels are short so a group fits
// a half-width panel. `asc`: lower is better (first click sorts lowest first). `style`: tint
// with the blue/slate style bands (pctCls(pct,false,true)), decided per GROUP column, not per
// stat — assist rate is quality in Ball Security and style in Style.
const HOME_FMT = Object.fromEntries(Object.values(STAT_CATS).flat().map(s => [s.key, s.fmt]));
const hPct = v => (v*100).toFixed(1)+'%';
const HOME_SHOT = (() => {     // Rim / Mid / 3PT rate + FG%, offense and defense, from SHOT_CATS
  const short = {'Rim':'Rim', 'Midrange':'Mid', '3-Pointers':'3PT'};
  const m = {};
  SHOT_CATS.forEach(c => {
    const s = short[c.name];
    m[c.rk] = s+' Rate'; m[c.fk] = s+' FG%'; m[c.drk] = 'Opp '+s+' Rate'; m[c.dfk] = 'Opp '+s+' FG%';
  });
  return m;
})();
function hc(key, label, opts={}){
  return {key, label: label || HOME_SHOT[key] || key,
    fmt: opts.fmt || HOME_FMT[key] || hPct, tip: TIPS[opts.tip || key] || '',
    asc: !!opts.asc, style: !!opts.style, value: opts.value || null, noPct: !!opts.noPct};
}
function hWinPct(r){
  const m = String(r.full_season_record || '').match(/(\d+)\D+(\d+)/);
  if (!m) return null;
  const g = (+m[1]) + (+m[2]);
  return g ? (+m[1]) / g : null;
}
const HC = {
  record:   hc('full_season_record','Record',{fmt:v=>v, value:hWinPct, noPct:true}),
  adj_em:   hc('adj_em','Adj EM'),
  adj_oe:   hc('adj_oe','Adj OE'),
  adj_de:   hc('adj_de','Adj DE',{asc:true}),
  ppp_diff: hc('ppp_diff','PPP Diff'),
  sos:      hc('elite_sos_rate','SOS',{style:true}),
  ppp_off:  hc('ppp_off_full','PPP Off'),
  ppp_def:  hc('ppp_def_full','PPP Def',{asc:true}),
  res_diff: hc('residual_diff','Resid Diff'),
  res_off:  hc('ppp_residual_off','Resid Off'),
  res_def:  hc('ppp_residual_def','Resid Def',{asc:true}),
  x_diff:   hc('xPPP_diff','xPPP Diff'),
  x_off:    hc('xPPP_off','xPPP Off'),
  x_def:    hc('xPPP_def','xPPP Def',{asc:true}),
  efg:      hc('efg_rate_off','eFG%'),
  efg_d:    hc('efg_rate_def','eFG% Allowed',{asc:true}),
  tov:      hc('tov_rate_off','TOV%',{asc:true}),
  tov_d:    hc('tov_rate_def','TOV Forced'),
  orb:      hc('orb_rate_off','ORB%'),
  drb:      hc('drb_rate_def','DRB%',{fmt:hPct, tip:'orb_rate_def'}),   // stored as the displayed 1 - orb_rate_def
  ftr:      hc('ft_rate_off','FT Rate'),
  ftr_d:    hc('ft_rate_def','FT Rate Allowed',{asc:true}),
  ftp:      hc('ft_pct_off','FT%'),
  blk_d:    hc('blk_pct_def','Block%'),
  ast:      hc('ast_pct_off','Assist Rate'),
  ast_d:    hc('ast_pct_def','Opp Assist Rate',{asc:true}),
  tempo:    hc('adj._t','Adj Tempo',{style:true}),
  talent:   hc('talent','Talent'),
  exp:      hc('exp.','Experience'),
  hgt:      hc('avg_hgt.','Avg Height'),
  ehgt:     hc('eff._hgt.','Eff Height'),
};
const hs = (key, opts={}) => hc(key, null, {...opts, style:true});   // shot-rate (style) column
const HOME_TEAM_GROUPS = [
  {name:'Overall', sort:'adj_em', cols:[HC.record, HC.adj_em, HC.adj_oe, HC.adj_de, HC.ppp_diff, HC.sos]},
  {name:'Possession Efficiency', cols:[HC.ppp_diff, HC.ppp_off, HC.ppp_def, HC.res_diff, HC.res_off, HC.res_def]},
  {name:'Shot Quality', cols:[HC.x_diff, HC.x_off, HC.x_def, hs('off_rim_rate_total'), hs('off_threes_rate_total'),
    hs('def_rim_rate_total'), hs('def_threes_rate_total')]},
  {name:'Offense', cols:[HC.adj_oe, HC.efg, HC.tov, HC.orb, HC.ftr]},
  {name:'Defense', cols:[HC.adj_de, HC.efg_d, HC.tov_d, HC.drb, HC.ftr_d, HC.blk_d]},
  {name:'Shooting', cols:[HC.efg, hc('off_rim_fg'), hc('off_long_twos_fg'), hc('off_threes_fg'),
    hs('off_rim_rate_total'), hs('off_long_twos_rate_total'), hs('off_threes_rate_total')]},
  {name:'Shot Defense', cols:[HC.efg_d, hc('def_rim_fg',null,{asc:true}), hc('def_long_twos_fg',null,{asc:true}),
    hc('def_threes_fg',null,{asc:true}), hs('def_rim_rate_total'), hs('def_long_twos_rate_total'), hs('def_threes_rate_total')]},
  {name:'Rebounding', cols:[HC.orb, HC.drb]},
  {name:'Ball Security', cols:[HC.tov, HC.tov_d, HC.ast, HC.ast_d]},
  {name:'Free Throws', cols:[HC.ftr, HC.ftp, HC.ftr_d]},
  {name:'Style', cols:[HC.tempo, hs('off_rim_rate_total'), hs('off_long_twos_rate_total'), hs('off_threes_rate_total'),
    {...HC.ast, style:true}]},
  {name:'Roster', cols:[HC.talent, HC.exp, HC.hgt, HC.ehgt]},
];
const homeGroup = name => HOME_TEAM_GROUPS.find(g => g.name === name) || HOME_TEAM_GROUPS[0];
function homeDefaultSort(g){            // Gate 1 table: the group's sort column, best first
  const col = g.cols.find(c => c.key === (g.sort || g.cols[0].key));
  return {key: col.key, dir: col.asc ? 'asc' : 'desc'};
}

// ── reusable leaderboard ─────────────────────────────────────────────────────
// renderLeaderboard(container, cfg) — sorted, ranked, tinted table + Show more / Show all.
// cfg: {rows, id:{label, html(r)}, cols, sort:{key,dir}, tie:{key,dir}, n, pageSize,
//       onSort(key), onShow(n), rowClass(r)?, tint(r,col)?, empty, footer}
// Ranks are positions in the current filter + sort. Values sort as stored (null last).
function lbValue(r, col){ return col.value ? col.value(r) : r[col.key]; }
function lbTint(r, col){
  if (col.noPct) return '';
  const p = r[col.key + '_pct'];
  if (p === null || p === undefined) return '';
  return pctCls(p, false, col.style).color;
}
function lbSort(rows, cols, sort, tie){
  const col = cols.find(c => c.key === sort.key) || cols[0];
  const sgn = sort.dir === 'asc' ? 1 : -1, tsg = tie && tie.dir === 'asc' ? 1 : -1;
  return rows.slice().sort((a, b) => {
    const va = lbValue(a, col), vb = lbValue(b, col);
    if (va === null || va === undefined) return (vb === null || vb === undefined) ? 0 : 1;
    if (vb === null || vb === undefined) return -1;
    if (va !== vb) return (va - vb) * sgn;
    return tie ? ((a[tie.key] ?? -Infinity) - (b[tie.key] ?? -Infinity)) * tsg : 0;
  });
}
function renderLeaderboard(container, cfg){
  const rows = lbSort(cfg.rows, cfg.cols, cfg.sort, cfg.tie);
  if (!rows.length) { container.innerHTML = `<div class="empty-state">${cfg.empty || 'Nothing matches the current filters.'}</div>`; return; }
  const n = Math.min(cfg.n, rows.length);
  const tint = cfg.tint || lbTint;
  let h = `<div class="roster-table-wrap home-table-wrap"><table class="roster-table explorer-table"><thead><tr>`;
  h += `<th class="explorer-rank-th">#</th><th class="roster-name-th">${cfg.id.label}</th>`;
  cfg.cols.forEach((c, i) => {
    const on = c.key === cfg.sort.key;
    const arrow = on ? (cfg.sort.dir === 'desc' ? ' ▾' : ' ▴') : '';
    const tipDir = i >= cfg.cols.length - 2 ? ' tip-left' : '';
    const tip = c.tip ? `<span class="info-icon" onclick="toggleTip(event,this)" style="margin-left:3px">i<span class="tooltip">${c.tip}</span></span>` : '';
    h += `<th class="roster-stat-th${tipDir}${on ? ' explorer-col-sorted' : ''}" data-sort="${c.key}" style="cursor:pointer;">${c.label}${arrow}${tip}</th>`;
  });
  h += `</tr></thead><tbody>`;
  rows.slice(0, n).forEach((r, i) => {
    h += `<tr class="roster-row${cfg.rowClass ? ' ' + cfg.rowClass(r) : ''}"><td class="explorer-rank-cell">${i + 1}</td>`;
    h += `<td class="roster-frozen-td roster-name-cell">${cfg.id.html(r)}</td>`;
    cfg.cols.forEach(c => {
      const v = r[c.key];
      const txt = v === null || v === undefined ? '—' : c.fmt(v);
      h += `<td class="roster-stat-td${c.key === cfg.sort.key ? ' explorer-col-sorted' : ''}"><span class="roster-raw-val ${tint(r, c)}">${txt}</span></td>`;
    });
    h += `</tr>`;
  });
  h += `</tbody></table></div>`;
  if (rows.length > n) {
    h += `<div class="explorer-more-bar"><button class="view-btn" data-show="${n + cfg.pageSize}">Show more</button> `
       + `<button class="view-btn" data-show="all">Show all (${rows.length})</button></div>`;
  }
  if (cfg.footer) h += cfg.footer;
  container.innerHTML = h;
  container.onclick = e => {
    const th = e.target.closest('th[data-sort]');
    if (th && !e.target.closest('.info-icon')) { cfg.onSort(th.dataset.sort); return; }
    const b = e.target.closest('button[data-show]');
    if (b) cfg.onShow(b.dataset.show === 'all' ? Infinity : parseInt(b.dataset.show));
  };
}

// ── data ─────────────────────────────────────────────────────────────────────
function homeRecords(payload){
  const cols = payload.columns;
  return payload.rows.map(r => Object.fromEntries(cols.map((c, i) => [c, r[i]])));
}
const homeLocal = () => isLocalDev() || location.hostname === '';   // h_year test hook: local dev only
async function homeFetch(url){
  const r = await fetch(url);
  if (!r.ok) throw new Error(url + ' ' + r.status);
  return r.json();
}
// Load the season to show: the h_year test data if asked for (local dev only), else the current
// season. A test year that fails to load falls back silently to the current season.
async function homeLoad(testYear){
  const cur = newestSeason();
  const want = testYear && testYear !== cur && homeLocal() && !HOME.failedYears.has(testYear) ? testYear : null;
  if (HOME.teams && HOME.year === (want || cur)) { HOME.testYear = want; return; }
  let payload = null, year = cur;
  if (want) {
    try { payload = await homeFetch(`_test_data/home_teams_${want}.json`); year = want; }
    catch (e) { payload = null; HOME.failedYears.add(want); }
  }
  if (!payload) payload = await homeFetch(`data/home_teams_${cur}.json`);
  HOME.teams = homeRecords(payload);
  HOME.year = year;
  HOME.testYear = year !== cur ? year : null;
  homeValidateAliases();
}
function homeValidateAliases(){
  const names = new Set(HOME.teams.map(t => t.team_name));
  HOME.aliases = {};
  const dropped = [];
  Object.entries(HOME_ALIASES).forEach(([k, v]) => names.has(v) ? (HOME.aliases[k] = v) : dropped.push(`${k}:${v}`));
  if (dropped.length) console.info('Home search: aliases with no matching team dropped:', dropped.join(', '));
}

// ── filters (shared state; the player panel reuses HOME.filter) ─────────────────
function homeScoped(rows){
  const f = HOME.filter;
  return rows.filter(r => (f.scope === 'all' || (f.scope === 'power' ? r.power_mid === 'Power' : r.power_mid === 'Mid-Major'))
    && (!f.conf || r.conference === f.conf));
}
function homeConfsInScope(){
  const f = HOME.filter;
  return [...new Set(HOME.teams.filter(r => f.scope === 'all' || (f.scope === 'power' ? r.power_mid === 'Power' : r.power_mid === 'Mid-Major'))
    .map(r => r.conference))].sort();
}
function homeRenderFilters(){
  document.querySelectorAll('#home-scope .view-btn').forEach(b => b.classList.toggle('active', b.dataset.scope === HOME.filter.scope));
  const sel = document.getElementById('home-conf');
  const confs = homeConfsInScope();
  if (HOME.filter.conf && !confs.includes(HOME.filter.conf)) HOME.filter.conf = '';
  sel.innerHTML = `<option value="">All conferences</option>` + confs.map(c => `<option value="${c.replace(/"/g, '&quot;')}">${c}</option>`).join('');
  sel.value = HOME.filter.conf;
}
function homeSetScope(scope){
  if (HOME.filter.scope === scope) return;
  HOME.filter.scope = scope; HOME.team.n = HOME_PAGE;
  homeRender(); syncURL('replace');
}
function homeSetConf(conf){
  HOME.filter.conf = conf; HOME.team.n = HOME_PAGE;
  homeRender(); syncURL('replace');
}

// ── team panel ───────────────────────────────────────────────────────────────
function homeSetGroup(name){
  const g = homeGroup(name);
  HOME.team.group = g.name; HOME.team.sort = homeDefaultSort(g); HOME.team.n = HOME_PAGE;
  homeGA('home_group', {panel:'teams', group:g.name});
  homeRender(); syncURL('replace');
}
function homeTeamSort(key){
  const g = homeGroup(HOME.team.group);
  const col = g.cols.find(c => c.key === key);
  const s = HOME.team.sort || homeDefaultSort(g);
  HOME.team.sort = s.key === key ? {key, dir: s.dir === 'asc' ? 'desc' : 'asc'}     // second click flips
                                 : {key, dir: col && col.asc ? 'asc' : 'desc'};    // first click: best first
  homeRender(); syncURL('replace');
}
function homeOpenTeam(name){
  homeGA('home_click', {panel:'teams', target:'team', name});
  goToTeamProfile(name, HOME.year);
}
function homeTeamCell(r){
  return `<div style="display:flex;align-items:center;gap:6px">`
    // thumb first; if it fails, the full-size logo once; if that fails too, hide (no retry loop)
    + `<img src="${TDIR_THUMB}${sf(r.team_name)}.png" loading="lazy" alt="" style="width:16px;height:16px;object-fit:contain" `
    + `onerror="if(this.dataset.full){this.onerror=null;this.style.visibility='hidden'}else{this.dataset.full='1';this.src=TDIR+'${sf(r.team_name)}.png'}"/>`
    + `<span class="pf-link" onclick="homeOpenTeam('${jsq(r.team_name)}')">${r.team_name}</span></div>`;
}
function homeRenderTeams(){
  const g = homeGroup(HOME.team.group);
  if (!HOME.team.sort || !g.cols.some(c => c.key === HOME.team.sort.key)) HOME.team.sort = homeDefaultSort(g);
  const early = pctActive(HOME.year) ? ''                       // same condition as renderTeamEarlyNote
    : `<div class="explorer-sort-hint">Early season: team ratings are still volatile.</div>`;
  renderLeaderboard(document.getElementById('home-teams'), {
    rows: homeScoped(HOME.teams), cols: g.cols, sort: HOME.team.sort,
    tie: {key:'adj_em', dir:'desc'}, n: HOME.team.n, pageSize: HOME_PAGE,
    id: {label:'Team', html: homeTeamCell},
    empty: 'No teams match the current filters.',
    footer: `<div class="explorer-sort-hint" style="margin-top:8px">Tint = national percentile among all D1 teams. Blue = style, not good or bad.</div>${early}`,
    onSort: homeTeamSort,
    onShow: n => { HOME.team.n = n; homeRenderTeams(); syncURL('replace'); },
  });
  document.getElementById('home-team-group').value = g.name;
}

// ── top strip + search ───────────────────────────────────────────────────────
function homeRenderStrip(){
  document.getElementById('home-intro').textContent =
    `Analytics for ${HOME.teams.length} D1 programs across ${indexYears().length} seasons, through ${yLabel(HOME.year)}. `
    + `Pick a team, or click any row to dive in.`;
}
const homeNorm = s => String(s).toLowerCase().replace(/[.'’]/g, '').replace(/\s+/g, ' ').trim();
function homeSearchMatches(q){
  q = homeNorm(q);
  if (!q) return [];
  const names = HOME.teams.map(t => t.team_name);
  const out = [];
  const add = n => { if (n && !out.includes(n)) out.push(n); };
  Object.entries(HOME.aliases).forEach(([k, v]) => { if (k === q) add(v); });
  Object.entries(HOME.aliases).forEach(([k, v]) => { if (q.length >= 2 && k.startsWith(q)) add(v); });
  names.filter(n => homeNorm(n).startsWith(q)).sort().forEach(add);
  names.filter(n => homeNorm(n).split(' ').some(w => w.startsWith(q))).sort().forEach(add);
  names.filter(n => homeNorm(n).includes(q)).sort().forEach(add);
  return out.slice(0, 8);
}
function homeSearchInput(){
  const inp = document.getElementById('home-search'), menu = document.getElementById('home-search-menu');
  const m = homeSearchMatches(inp.value);
  menu.innerHTML = m.map(n => `<div class="mf-check-item" data-team="${n.replace(/"/g, '&quot;')}">${n}</div>`).join('');
  menu.style.display = m.length ? 'block' : 'none';
}
function homeSearchPick(name){
  const inp = document.getElementById('home-search');
  homeGA('home_search', {query_length: inp.value.length});      // length only, never the text
  inp.value = ''; document.getElementById('home-search-menu').style.display = 'none';
  homeOpenTeam(name);
}

// ── wiring, render, routing ──────────────────────────────────────────────────
function homeGA(name, params){ gaEvent(name, params); }        // nav.js: skipped on local dev
function homeWire(){
  if (HOME.wired) return;
  HOME.wired = true;
  document.getElementById('home-scope').innerHTML = HOME_SCOPES.map(([k, l]) =>
    `<button class="view-btn" data-scope="${k}" onclick="homeSetScope('${k}')">${l}</button>`).join('');
  document.getElementById('home-team-group').innerHTML =
    HOME_TEAM_GROUPS.map(g => `<option value="${g.name}">${g.name}</option>`).join('');
  const inp = document.getElementById('home-search'), menu = document.getElementById('home-search-menu');
  inp.addEventListener('input', homeSearchInput);
  inp.addEventListener('keydown', e => {
    if (e.key === 'Enter') { const m = homeSearchMatches(inp.value); if (m.length) homeSearchPick(m[0]); }
    if (e.key === 'Escape') menu.style.display = 'none';
  });
  menu.addEventListener('mousedown', e => {                  // mousedown: before the input's blur
    const it = e.target.closest('[data-team]'); if (it) { e.preventDefault(); homeSearchPick(it.dataset.team); }
  });
  inp.addEventListener('blur', () => { menu.style.display = 'none'; });
}
function homeRender(){
  if (!HOME.teams) return;
  homeRenderStrip(); homeRenderFilters(); homeRenderTeams();
}
function homeYearParam(params){
  const y = parseInt(params.get('h_year'));
  return isNaN(y) ? null : y;
}
// switchTab('home') -> lazy init. On the first load the URL's h_year decides the season.
function initHome(){
  homeWire();
  if (!HOME.loading) {
    HOME.loading = homeLoad(homeYearParam(new URLSearchParams(location.search)))
      .then(homeRender)
      .catch(e => { document.getElementById('home-teams').innerHTML = `<div class="empty-state">Could not load the team data.</div>`; console.error(e); });
  }
  return HOME.loading;
}
function goHome(){ switchTab('home', document.querySelector('.nav-tab[data-tab="home"]')); window.scrollTo(0, 0); }

// URL -> state (after switchTab). Missing params mean defaults, so Back restores exactly.
async function homeApplyRoute(params){
  await initHome();
  const scope = params.get('h_scope');
  HOME.filter.scope = ['power', 'mid'].includes(scope) ? scope : 'all';
  HOME.filter.conf = params.get('h_conf') || '';
  const g = homeGroup(params.get('h_group') || 'Overall');
  HOME.team.group = g.name;
  const [sk, sd] = String(params.get('h_sort') || '').split(':');
  HOME.team.sort = g.cols.some(c => c.key === sk) && ['asc', 'desc'].includes(sd) ? {key:sk, dir:sd} : homeDefaultSort(g);
  const n = params.get('h_n');
  HOME.team.n = n === 'all' ? Infinity : (parseInt(n) > 0 ? parseInt(n) : HOME_PAGE);
  try { await homeLoad(homeYearParam(params)); } catch (e) { console.error(e); }
  homeRender();
}
// state -> URL (defaults omitted). Room for the player panel next: hp_*, h_view.
function homeRouteParams(p){
  const g = homeGroup(HOME.team.group), d = homeDefaultSort(g), s = HOME.team.sort || d;
  if (HOME.filter.scope !== 'all') p.set('h_scope', HOME.filter.scope);
  if (HOME.filter.conf) p.set('h_conf', HOME.filter.conf);
  if (g.name !== 'Overall') p.set('h_group', g.name);
  if (s.key !== d.key || s.dir !== d.dir) p.set('h_sort', `${s.key}:${s.dir}`);
  if (HOME.team.n !== HOME_PAGE) p.set('h_n', HOME.team.n === Infinity ? 'all' : String(HOME.team.n));
  if (HOME.testYear) p.set('h_year', String(HOME.testYear));
}

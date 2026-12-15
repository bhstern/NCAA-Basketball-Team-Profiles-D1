// ── HOME ──────────────────────────────────────────────────────────────────────
// Landing tab. Loads ONLY data/home_teams_{Y}.json (pipeline t07): one row per team, each stat's
// raw value (display precision) + its national percentile `<stat>_pct` (0-1, already oriented
// so higher = better for lower-is-better stats), and the player panel's home_players_t1_{Y}.json
// (fetched when the player panel first renders) + home_players_t2_{Y}.json (fetched only when the
// tier is Tier 1+2). Never cbb_*.json or the explorer players_*.json.
// Season Y: ?h_year (every season in data/index.json, 2016 on; each has its Home files), default
// the newest season = newestSeason() (core.js), which is never written to the URL. An h_year that is
// not a season, or a season whose file fails to load, shows a visible notice and the newest season.
// Each season's files are fetched once and cached per season (switching back never refetches).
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
  year:null,            // season on screen (?h_year; the newest season has no param)
  teams:null,           // team records of the season on screen (rebuilt from the columnar file)
  cache:{},             // year -> {teams} once loaded, {pending} while loading
  pcache:{},            // year -> player-file cache of a season not on screen (see homePlayersYear)
  loading:null,         // in-flight first load promise
  loadToken:0,          // the latest season switch / route restore wins
  notice:'',            // one-line plain-language notice above the key (bad season, conference reset)
  wired:false,
  aliases:{},           // validated HOME_ALIASES
  filter:{scope:'all', conf:''},
  team:{group:'Overall', sort:null, n:HOME_PAGE},
  player:{group:'Impact', sort:null, n:HOME_PAGE, tier:null, pos:'all'},   // tier null = season default
  players:{year:null, t1:null, t2:null, pending:{}, token:0, failed:false},
  view:'teams',         // below 768px only: which panel is shown (h_view)
  rendered:false,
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
    fmt: opts.fmt || HOME_FMT[key] || hPct, tip: opts.tipText || TIPS[opts.tip || key] || '',
    asc: !!opts.asc, style: !!opts.style, value: opts.value || null, noPct: !!opts.noPct};
}
// "vs xPPP" columns: Home-only labels and plain-words tooltips (Team Profile keeps its own).
const HOME_RESID_TIPS = {
  off:'Actual points per possession minus the points per possession the shot quality predicted. Positive = scoring more than the shot quality predicts.',
  def:'On defense (opponents\' possessions): actual points per possession minus the points per possession the shot quality predicted. Lower is better: negative = holding opponents below what their shot quality predicts.',
  net:'Offense minus defense, each measured as actual points per possession minus the points per possession the shot quality predicted. Positive = beating shot quality overall.',
};
// Record "W-L" -> [wins, losses], or null.
function hRecord(r){
  const m = String(r.full_season_record || '').match(/^(\d+)\D+(\d+)/);
  return m ? [+m[1], +m[2]] : null;
}
const HC = {
  adj_em:   hc('adj_em','Adj EM'),
  adj_oe:   hc('adj_oe','Adj OE'),
  adj_de:   hc('adj_de','Adj DE',{asc:true}),
  ppp_diff: hc('ppp_diff','PPP Diff'),
  sos:      hc('elite_sos_rate','SOS'),
  ppp_off:  hc('ppp_off_full','PPP Off'),
  ppp_def:  hc('ppp_def_full','PPP Def',{asc:true}),
  res_diff: hc('residual_diff','Net vs xPPP',{tipText:HOME_RESID_TIPS.net}),
  res_off:  hc('ppp_residual_off','Off vs xPPP',{tipText:HOME_RESID_TIPS.off}),
  res_def:  hc('ppp_residual_def','Def vs xPPP',{asc:true, tipText:HOME_RESID_TIPS.def}),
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
  blk_o:    hc('blk_pct_off','Own Shots Blocked%',{asc:true,
              tipText:'Share of your own shots that get blocked. Lower is better.'}),
  orb_net:  hc('orb_rate_net','Net ORB%',{fmt:v => (v>0?'+':'')+(v*100).toFixed(1)+'%',
              tipText:'Your offensive rebound rate minus your opponents\' offensive rebound rate.'}),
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
  {name:'Overall', sort:'adj_em', cols:[HC.adj_em, HC.adj_oe, HC.adj_de, HC.ppp_diff, HC.sos]},
  {name:'Offense', cols:[HC.adj_oe, HC.efg, HC.tov, HC.orb, HC.ftr]},
  {name:'Defense', cols:[HC.adj_de, HC.efg_d, HC.tov_d, HC.drb, HC.ftr_d, HC.blk_d]},
  {name:'Shooting', cols:[HC.efg, hs('off_rim_rate_total'), hc('off_rim_fg'), hs('off_long_twos_rate_total'), hc('off_long_twos_fg'),
    hs('off_threes_rate_total'), hc('off_threes_fg')]},
  {name:'Shot Defense', cols:[HC.efg_d, hs('def_rim_rate_total'), hc('def_rim_fg',null,{asc:true}),
    hs('def_long_twos_rate_total'), hc('def_long_twos_fg',null,{asc:true}), hs('def_threes_rate_total'), hc('def_threes_fg',null,{asc:true})]},
  {name:'Rebounding', cols:[HC.orb, HC.drb, HC.orb_net]},
  {name:'Ball Security', cols:[HC.tov, HC.tov_d, HC.ast, HC.ast_d, HC.blk_o]},
  {name:'Free Throws', cols:[HC.ftr, HC.ftp, HC.ftr_d]},
  {name:'Style', cols:[HC.tempo, hs('off_rim_rate_total'), hs('off_long_twos_rate_total'), hs('off_threes_rate_total'),
    {...HC.ast, style:true}]},
  {name:'Roster', cols:[HC.talent, HC.exp, HC.hgt, HC.ehgt]},
  {name:'Possession Efficiency', cols:[HC.ppp_diff, HC.ppp_off, HC.ppp_def, HC.res_diff, HC.res_off, HC.res_def]},
  {name:'Shot Quality', cols:[HC.x_diff, HC.x_off, HC.x_def, hs('off_rim_rate_total'), hs('off_threes_rate_total'),
    hs('def_rim_rate_total'), hs('def_threes_rate_total')]},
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
function lbPct(r, col){                 // national percentile 0-100 under the value, or null
  if (col.noPct) return null;
  const p = r[col.key + '_pct'];
  return p === null || p === undefined ? null : Math.round(p * 100);
}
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
// Home tables only: an exactly-100% value reads "100%", not "100.0%" (display only; sorting uses the value).
const homeTrim100 = t => t === '100.0%' ? '100%' : t;
function renderLeaderboard(container, cfg){
  const rows = lbSort(cfg.rows, cfg.cols, cfg.sort, cfg.tie);
  if (!rows.length) { container.innerHTML = `<div class="empty-state">${cfg.empty || 'Nothing matches the current filters.'}</div>`; return; }
  const cap = cfg.maxRows || Infinity;                 // "Show all" shows at most this many
  const shown = Math.min(rows.length, cap);
  const n = Math.min(cfg.n, shown);
  const ids = Array.isArray(cfg.id) ? cfg.id : [cfg.id]; // identity columns; the first one is sticky
  const tint = cfg.tint || lbTint, pctOf = cfg.pct || lbPct;
  let h = `<div class="home-fade"><div class="roster-table-wrap home-table-wrap"><table class="roster-table explorer-table"><thead><tr>`;
  h += `<th class="explorer-rank-th">#</th>`;
  ids.forEach((c, i) => { h += `<th class="${i ? 'roster-scroll-th' : 'roster-name-th'}">${c.label}</th>`; });
  cfg.cols.forEach((c, i) => {
    const on = c.key === cfg.sort.key;
    const arrow = on ? (cfg.sort.dir === 'desc' ? ' ▾' : ' ▴') : '';
    const tipDir = i >= cfg.cols.length - 2 ? ' tip-left' : '';
    const tip = c.tip ? `<span class="info-icon" onclick="toggleTip(event,this)" style="margin-left:3px">i<span class="tooltip">${c.tip}</span></span>` : '';
    const capt = on && cfg.sortCaption ? `<div class="home-floor-cap">${cfg.sortCaption}</div>` : '';
    h += `<th class="roster-stat-th${tipDir}${on ? ' explorer-col-sorted' : ''}" data-sort="${c.key}" style="cursor:pointer;">${c.label.replace(/\n/g, '<br>')}${arrow}${tip}${capt}</th>`;
  });
  h += `</tr></thead><tbody>`;
  rows.slice(0, n).forEach((r, i) => {
    h += `<tr class="roster-row${cfg.rowClass ? ' ' + cfg.rowClass(r) : ''}"><td class="explorer-rank-cell">${i + 1}</td>`;
    ids.forEach((c, k) => { h += `<td class="roster-frozen-td${k ? '' : ' roster-name-cell'}">${c.html(r)}</td>`; });
    cfg.cols.forEach(c => {
      const v = r[c.key];
      const txt = homeTrim100(c.text ? c.text(r) : (v === null || v === undefined ? '—' : c.fmt(v)));
      const st = cfg.state ? cfg.state(r, c) : null;
      let cell;
      if (st && st.kind !== 'faded') {          // below the faded band, or no attempts: gray, untinted, no number
        cell = `<span class="roster-raw-val home-muted" title="${st.tip}">${st.kind === 'none' ? '—' : txt}</span>`;
      } else {
        let t = tint(r, c);
        const pn = v === null || v === undefined ? null : pctOf(r, c);
        // faded: quality tints use their .pct-*-muted variant; style bands have none -> .home-faded opacity
        if (st && t) t = /^pct-(elite|good|avg|below|poor)$/.test(t) ? t + '-muted' : t + (/-muted$/.test(t) ? '' : ' home-faded');
        const tip = st ? ` title="${st.tip}"` : '';
        cell = pn === null ? `<span class="roster-raw-val ${t}"${tip}>${txt}</span>`
          : `<div class="roster-pct-cell"${tip}><span class="roster-raw-val ${t}">${txt}</span><span class="roster-pct-num ${t}">${pn}</span></div>`;
      }
      h += `<td class="roster-stat-td${c.key === cfg.sort.key ? ' explorer-col-sorted' : ''}">${cell}</td>`;
    });
    h += `</tr>`;
  });
  h += `</tbody></table></div></div>`;
  if (n < shown) {
    const all = rows.length > cap ? `Show top ${cap} of ${rows.length}` : `Show all ${shown}`;
    h += `<div class="explorer-more-bar home-more-bar"><button class="view-btn home-more-btn" data-show="${n + cfg.pageSize}">Show ${Math.min(cfg.pageSize, shown - n)} more</button>`
       + `<button class="view-btn home-more-btn" data-show="all">${all}</button></div>`;
  }
  if (rows.length > cap && n >= cap && cfg.capNote) h += cfg.capNote(rows.length);
  if (cfg.footer) h += cfg.footer;
  container.innerHTML = h;
  homeWatchFade(container.querySelector('.home-fade'));
  container.onclick = e => {
    const th = e.target.closest('th[data-sort]');
    if (th && !e.target.closest('.info-icon')) { cfg.onSort(th.dataset.sort); return; }
    const b = e.target.closest('button[data-show]');
    if (b) cfg.onShow(b.dataset.show === 'all' ? Infinity : parseInt(b.dataset.show));
  };
}

// Right-edge fade while more columns sit off to the right (gone at the end of the scroll).
const HOME_FADE_RO = typeof ResizeObserver === 'function'
  ? new ResizeObserver(es => es.forEach(e => homeFadeUpdate(e.target.closest('.home-fade')))) : null;
function homeFadeUpdate(f){
  if (!f) return;
  const w = f.querySelector('.roster-table-wrap');
  // Sticky header (Spec N, side by side only): a table that fits its panel gets .home-fit, whose
  // wrap does not scroll and is not flipped (styles.css), so its header row pins under the site nav.
  // A table that needs sideways scrolling keeps the Spec M2 flip (scrollbar above) and no sticky header.
  const over = w.querySelector('table').getBoundingClientRect().width - w.clientWidth > 1;
  f.classList.toggle('home-fit', !over);
  if (f.dataset.fit !== String(!over)) {
    f.dataset.fit = String(!over);
    requestAnimationFrame(homeAlign);          // a scrollbar came or went: re-level the two tables
  }
  f.classList.toggle('home-fade-on', w.scrollWidth - w.clientWidth - w.scrollLeft > 1);
}
function homeWatchFade(f){
  if (!f) return;
  const w = f.querySelector('.roster-table-wrap');
  w.addEventListener('scroll', () => homeFadeUpdate(f), {passive:true});
  if (HOME_FADE_RO) { HOME_FADE_RO.observe(w); HOME_FADE_RO.observe(w.querySelector('table')); }
  homeFadeUpdate(f);
}

// ── data ─────────────────────────────────────────────────────────────────────
function homeRecords(payload){
  const cols = payload.columns;
  return payload.rows.map(r => Object.fromEntries(cols.map((c, i) => [c, r[i]])));
}
async function homeFetch(url){
  const r = await fetch(url);
  if (!r.ok) throw new Error(url + ' ' + r.status);
  return r.json();
}
// ?h_year -> {year, bad}: no param = the newest season; anything that is not a season = bad.
function homeYearParam(params){
  const raw = params.get('h_year');
  if (raw === null) return {year: newestSeason(), bad: false};
  const y = /^\d{4}$/.test(raw.trim()) ? parseInt(raw, 10) : NaN;
  return indexYears().includes(y) ? {year: y, bad: false} : {year: newestSeason(), bad: true};
}
const homeUnavailable = () => `That season isn't available. Showing ${yLabel(newestSeason())}.`;
function homeTeamsFile(year){              // one fetch per season, then cached
  const c = HOME.cache[year];
  if (c && c.teams) return Promise.resolve(c.teams);
  if (c && c.pending) return c.pending;
  const pending = homeFetch(`data/home_teams_${year}.json`)
    .then(p => (HOME.cache[year] = {teams: homeRecords(p)}).teams)
    .catch(e => { delete HOME.cache[year]; throw e; });     // a later visit may try again
  HOME.cache[year] = {pending};
  return pending;
}
// Put `year` on screen. If its file fails: the notice, then the newest season (never silently).
async function homeLoad(year){
  let teams;
  try { teams = await homeTeamsFile(year); }
  catch (e) {
    const cur = newestSeason();
    if (year === cur) throw e;
    HOME.notice = homeUnavailable();
    year = cur;
    teams = await homeTeamsFile(cur);
  }
  HOME.teams = teams;
  HOME.year = year;
  homeValidateAliases();
}
// After a season change: a conference the new season does not have goes back to All, with a notice.
function homeCheckConf(){
  const c = HOME.filter.conf;
  if (!c || HOME.teams.some(t => t.conference === c)) return;
  HOME.filter.conf = '';
  HOME.notice = (HOME.notice ? HOME.notice + ' ' : '') + `${c} isn't in the ${yLabel(HOME.year)} season, so Conference is back to All.`;
}
function homeShowLoading(year){            // the panels' loading state while a season's file is fetched
  if (HOME.cache[year] && HOME.cache[year].teams) return;
  document.getElementById('home-teams').innerHTML = `<div class="empty-state">Loading teams…</div>`;
}
// The Season selector: a navigation (pushState), so Back / Forward walk the seasons.
async function homeSetYear(v){
  const y = parseInt(v, 10);
  if (y === HOME.year || !indexYears().includes(y)) return;
  const tok = ++HOME.loadToken;
  HOME.notice = '';
  homeShowLoading(y);
  try { await homeLoad(y); }
  catch (e) {
    if (tok !== HOME.loadToken) return;
    HOME.notice = `Could not load the ${yLabel(y)} season. Showing ${yLabel(HOME.year)}.`;
    homeRender(); console.error(e); return;
  }
  if (tok !== HOME.loadToken) return;
  HOME.team.n = HOME_PAGE; HOME.player.n = HOME_PAGE;
  homeCheckConf();
  homePlayerSearchReset();
  homeRender(); syncURL('push');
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
  HOME.filter.conf = conf; HOME.notice = ''; HOME.team.n = HOME_PAGE;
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
function homeOpenTeam(name, panel='teams'){
  homeGA('home_click', {panel, target:'team', name});
  homeGoTeam(name);
}
// Every Home link to a team lands on Team Profile's Team Stats view for the season on screen.
// Team Profile keeps whichever sub-tab was last shown (nav.js profileSubTab), so a Roster visit
// earlier in the session would stick: switch back to Stats first, inside the same route batch,
// so the click is still one Back entry and its URL carries no sub=roster. Team Profile opened any
// other way (its picker, Conference Context, Explorer, player pages) is untouched.
function homeGoTeam(name){
  routeBatch(() => {
    if (profileSubTab() === 'roster') switchProfileSubTab('stats', document.getElementById('pst-stats'));
    goToTeamProfile(name, HOME.year);
  });
}
function homeTeamLink(name, panel, sub=''){
  return `<div style="display:flex;align-items:center;gap:6px">`
    // thumb first; if it fails, the full-size logo once; if that fails too, hide (no retry loop)
    + `<img src="${TDIR_THUMB}${sf(name)}.png" loading="lazy" alt="" style="width:16px;height:16px;object-fit:contain" `
    + `onerror="if(this.dataset.full){this.onerror=null;this.style.visibility='hidden'}else{this.dataset.full='1';this.src=TDIR+'${sf(name)}.png'}"/>`
    + `<div class="home-id"><span class="pf-link" onclick="homeOpenTeam('${jsq(name)}','${panel}')">${name}</span>${sub}</div></div>`;
}
// Short conference name for the record line: the file's names are already short except a few
// that end in " Conference" (United Athletic Conference, Metro Conference); CSS caps the width.
const HOME_CONF_ABBR = {                                // chosen abbreviations (the full name stays in the title)
  'Missouri Valley':'MVC', 'United Athletic Conference':'United', 'Conference USA':'CUSA', 'Mountain West':'MWC',
  'America East':'AmEast', 'Atlantic Sun':'ASUN', 'Ohio Valley':'OVC', 'Independent':'Ind.', 'Northeast':'NEC',
};
const homeConfShort = c => HOME_CONF_ABBR[c] || String(c || '').replace(/ Conference$/, '');
function homeTeamCell(r){
  // "9-0 · Big Ten" while the Conference filter is All conferences; record only inside one conference
  const conf = !HOME.filter.conf && r.conference
    ? `${r.full_season_record ? ' · ' : ''}<span class="home-conf" title="${String(r.conference).replace(/"/g, '&quot;')}">${homeConfShort(r.conference)}</span>` : '';
  const rec = r.full_season_record || conf ? `<span class="home-sub">${r.full_season_record || ''}${conf}</span>` : '';
  return homeTeamLink(r.team_name, 'teams', rec);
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
    footer: early,
    onSort: homeTeamSort,
    onShow: n => { HOME.team.n = n; homeRenderTeams(); syncURL('replace'); },
  });
  document.getElementById('home-team-group').value = g.name;
  homeAlign();
}

// Side by side (above 768px) row #k of Teams sits beside row #k of Players: both tables start at the
// same y and their header rows share one height (rows have one fixed height, styles.css). Measured
// after every render of either panel, on resize and once the fonts are in. Below 768px: nothing.
function homeAlign(){
  const ct = document.getElementById('home-teams'), cp = document.getElementById('home-player-table');
  const ft = ct.querySelector('.home-fade'), fp = cp.querySelector('.home-fade');
  ct.style.paddingTop = cp.style.paddingTop = '';    // padding, not margin: a margin collapses into the filter row's
  [ft, fp].forEach(f => { if (f) f.querySelector('thead tr').style.height = ''; });
  if (HOME_MQ.matches || !ft || !fp || !document.getElementById('tab-home').classList.contains('active')) return;
  const nav = document.querySelector('nav');           // sticky site nav: pinned headers sit just below it
  document.getElementById('tab-home').style.setProperty('--home-sticky-top', (nav ? nav.getBoundingClientRect().height : 0) + 'px');
  const ht = ft.querySelector('thead tr'), hp = fp.querySelector('thead tr');
  const h = Math.max(ht.getBoundingClientRect().height, hp.getBoundingClientRect().height);
  ht.style.height = hp.style.height = h + 'px';
  // the tables themselves: a horizontal scrollbar above one table (styles.css) moves only that table
  const d = fp.querySelector('table').getBoundingClientRect().top - ft.querySelector('table').getBoundingClientRect().top;
  if (d > 0) ct.style.paddingTop = d + 'px'; else if (d < 0) cp.style.paddingTop = -d + 'px';
}


// ── player panel ─────────────────────────────────────────────────────────────
// Labels, formats and tooltips come from the Player Explorer (EXPLORER_STAT_TABS, EXPLORER_TIPS).
// The attempts-per-game columns (†) have no percentile, so they are never tinted.
const HOME_PDEF = Object.fromEntries(Object.values(EXPLORER_STAT_TABS).flat().map(s => [s.key, s]));
function pc(key, opts={}){
  const d = HOME_PDEF[key] || {};
  return {key, label: opts.label || d.label || key, fmt: opts.fmt || d.fmt || (v => fmtNumE(v)),
    tip: opts.tipText || EXPLORER_TIPS[key] || '', asc: !!opts.asc, style: !!opts.style, noPct: !!opts.noPct,
    value: null, text: opts.text || null};
}
// "M/A" cell: the stored makes per game (*_made_pg, read from the explorer file by p107) over the
// stored attempts, formatted by the Explorer's own fmtMAE so the strings are the Explorer's. A file
// without the made column shows attempts only. Sorts by attempts (the column key); no percentile, no tint.
function pMA(att, made, label){
  return pc(att, {label, style:true, noPct:true, tipText:'Made / attempted per game. Sorts by attempts.',
    text: r => made in r ? fmtMAE(r, made, att) : fmtNumE(r[att], 1)});
}
const PC = {
  bpm:pc('bpm'), obpm:pc('obpm'), dbpm:pc('dbpm'), ortg:pc('ortg'), drtg:pc('drtg', {asc:true}),
  usg:pc('usage_pct', {style:true}),
  ppg:pc('ppg'), ppp:pc('ppp_used'), ts:pc('ts'), p40:pc('pts_per_40'),
  efg:pc('efg'),
  a3:pMA('three_att_pg', 'three_made_pg', '3P M/A'), fg3:pc('three_fg_pct'),
  a2:pMA('two_att_pg', 'two_made_pg', '2P M/A'), fg2:pc('two_fg_pct', {label:'2PT%'}),      // Home label only
  aft:pMA('ft_att_pg', 'ft_made_pg', 'FT M/A'), ftp:pc('ft_pct'),
  r3:pc('three_rate', {style:true}), rrim:pc('rim_rate', {style:true}), rmid:pc('midrange_rate', {style:true, label:'Mid Rate'}),
  ftr:pc('ft_rate'),       // FT Rate: quality (higher = better)
  // FGA/G: the stored fga_pg, a volume stat: neutral (no tint, no percentile), no floor
  fga:pc('fga_pg', {label:'FGA/G', noPct:true, fmt:v => fmtNumE(v, 1), tipText:'Field-goal attempts per game.'}),
  // zone FG% (Explorer format); floors on the stored zone attempts per game (HOME_FLOORS)
  fgrim:pc('rim_fg_pct', {label:'Rim FG%'}), fgmid:pc('midrange_fg_pct', {label:'Mid FG%'}),
  // MPG: the stored minutes_per_game, Explorer format (1 decimal); neutral like FGA/G, no floor
  mpg:pc('minutes_per_game', {label:'MPG', noPct:true, fmt:v => fmtNumE(v, 1), tipText:'Minutes per game.'}),
  ast:pc('astpg'), ato:pc('ast_tov_ratio'), astp:pc('ast_pct'), tov:pc('tov_pct', {asc:true}),
  reb:pc('rebpg'), orp:pc('or_pct'), drp:pc('dr_pct'), r40:pc('reb_per_40'),
  stl:pc('stlpg'), blk:pc('blkpg'), stlp:pc('stl_pct'), blkp:pc('blk_pct'), stk:pc('stocks_per_40'),
};
const HOME_PLAYER_GROUPS = [
  // Spec N: context columns (MPG, USG%) lead; `sort` keeps each group's default sort column
  {name:'Impact', sort:'bpm', cols:[PC.mpg, PC.usg, PC.bpm, PC.obpm, PC.dbpm, PC.ortg, PC.drtg]},
  {name:'Scoring', sort:'ppg', cols:[PC.usg, PC.ppg, PC.ppp, PC.ts, PC.p40, PC.ftr]},
  {name:'Shooting', cols:[PC.efg, PC.a3, PC.fg3, PC.a2, PC.fg2, PC.aft, PC.ftp]},
  // Shot Profile (Spec L): one group for volume, where the shots come from and how they go in
  {name:'Shot Profile', sort:'fga_pg', cols:[PC.fga, PC.rrim, PC.fgrim, PC.rmid, PC.fgmid, PC.r3, PC.fg3]},
  {name:'Playmaking', sort:'astpg', cols:[PC.usg, PC.ast, PC.ato, PC.astp, PC.tov]},
  {name:'Rebounding', cols:[PC.reb, PC.orp, PC.drp, PC.r40]},
  {name:'Defense', cols:[PC.dbpm, PC.drtg, PC.stl, PC.blk, PC.stlp, PC.blkp, PC.stk]},
];
const HOME_PLAYER_GROUP_ALIASES = {'Shot Zones':'Shot Profile'};   // retired group names in old URLs
const homePlayerGroup = name => HOME_PLAYER_GROUPS.find(g => g.name === (HOME_PLAYER_GROUP_ALIASES[name] || name)) || HOME_PLAYER_GROUPS[0];
// Volume floors: applied only while sorting by that column. Attempts are stored at 1 decimal,
// so the FGA sum gets a tiny epsilon (1.9 + 2.1 must count as 4.0).
const HOME_FGA = r => (r.two_att_pg || 0) + (r.three_att_pg || 0);
const HOME_FGA_STORED = r => r.fga_pg || 0;     // Shot Profile rates: the stored FGA/G (Spec I)
// Sort floor = the FULL threshold: while sorting by one of these columns only players at or above
// `min` appear (caption `cap`). eFG% / TS% use FGA/G as two_att_pg + three_att_pg; the four Shot
// Profile rates use the stored fga_pg; Rim / Mid FG% use the stored zone attempts per game.
// `pct`: a shooting percentage (zero attempts -> dash); the Shot Profile rates are not.
const HOME_FLOORS = {
  three_fg_pct:{min:2.0, att:r => r.three_att_pg || 0, cap:'Min. 2.0 3PA/G', what:'three-point', unit:'3PA', pct:true},
  two_fg_pct:{min:3.0, att:r => r.two_att_pg || 0, cap:'Min. 3.0 2PA/G', what:'two-point', unit:'2PA', pct:true},
  ft_pct:{min:1.5, att:r => r.ft_att_pg || 0, cap:'Min. 1.5 FTA/G', what:'free-throw', unit:'FTA', pct:true},
  efg:{min:3.0, att:HOME_FGA, cap:'Min. 3.0 FGA/G', what:'field-goal', unit:'FGA', pct:true},
  ts:{min:3.0, att:HOME_FGA, cap:'Min. 3.0 FGA/G', what:'field-goal', unit:'FGA', pct:true},
  three_rate:{min:3.0, att:HOME_FGA_STORED, cap:'Min. 3.0 FGA/G', what:'field-goal', unit:'FGA'},
  rim_rate:{min:3.0, att:HOME_FGA_STORED, cap:'Min. 3.0 FGA/G', what:'field-goal', unit:'FGA'},
  midrange_rate:{min:3.0, att:HOME_FGA_STORED, cap:'Min. 3.0 FGA/G', what:'field-goal', unit:'FGA'},
  ft_rate:{min:3.0, att:HOME_FGA_STORED, cap:'Min. 3.0 FGA/G', what:'field-goal', unit:'FGA'},
  rim_fg_pct:{min:2.0, att:r => r.rim_att_pg || 0, cap:'Min. 2.0 rim FGA/G', what:'rim', unit:'rim FGA', pct:true},
  midrange_fg_pct:{min:2.0, att:r => r.midrange_att_pg || 0, cap:'Min. 2.0 mid FGA/G', what:'mid-range', unit:'mid FGA', pct:true},
};
// Lower bound of the FADED band (ranked, shown faded); below it the value is gray and unranked.
const HOME_DISPLAY_FLOORS = {three_fg_pct:1.0, two_fg_pct:2.0, ft_pct:1.0, efg:2.0, ts:2.0,
  three_rate:2.0, rim_rate:2.0, midrange_rate:2.0, ft_rate:2.0, rim_fg_pct:1.0, midrange_fg_pct:1.0};
// Display state of a floored cell (display only: sorting, floors, URLs and raw values unchanged):
// null = full (tint + number); {kind:'faded'} muted tint + number; {kind:'below'} gray, no number;
// {kind:'none'} attempts display 0.0 -> dash.
function homeShotState(r, col){
  const f = HOME_FLOORS[col.key];
  if (!f) return null;
  const a = f.att(r);
  if (f.pct && a < 0.05) return {kind:'none', tip:'No attempts.'};
  if (a >= f.min - 1e-9) return null;
  if (a >= HOME_DISPLAY_FLOORS[col.key] - 1e-9)
    return {kind:'faded', tip:`Small sample (${a.toFixed(1)} ${f.unit} per game): ranked, shown faded.`};
  return {kind:'below', tip:`Below ${f.min.toFixed(1)} ${f.what} attempts per game: not ranked.`};
}
const HOME_POS = [['all','All'],['Guard','Guards'],['Wing','Wings'],['Big','Bigs']];
const HOME_TIERS = [['1','Tier 1'],['12','Tier 1+2']];
const HOME_PLAYER_MAX = 300;
const HOME_TIER_TIP = 'Tier 1 = 10+ games and 10+ MPG. Tier 1+2 also includes players with 5+ games and 5+ MPG.';
// Season default: Tier 1 once percentiles are active, else Tier 1+2. An explicit choice (hp_tier) wins.
function homeTier(){ return HOME.player.tier || (pctActive(HOME.year) ? '1' : '12'); }

function homePlayersYear(){             // HOME.players = the player-file cache of the season on screen
  if (HOME.players.year === HOME.year) return;
  if (HOME.players.year !== null) HOME.pcache[HOME.players.year] = HOME.players;   // kept: no refetch
  HOME.players = HOME.pcache[HOME.year] || {year:HOME.year, t1:null, t2:null, pending:{}, token:0, failed:false};
  HOME.players.failed = false;                 // a season that failed earlier may try again
}
function homeLoadPlayers(keys){
  homePlayersYear();
  const P = HOME.players;
  return Promise.all(keys.map(k => {
    if (P[k]) return null;
    if (!P.pending[k]) P.pending[k] = homeFetch(`data/home_players_${k}_${P.year}.json`)
      .then(p => { P[k] = homeRecords(p); })     // P is that season's own cache
      .finally(() => { delete P.pending[k]; });
    return P.pending[k];
  }));
}
function homePlayerTint(r, col){
  if (col.noPct || !pctActive(HOME.year)) return '';
  const p = r[col.key + '_pct'];
  if (p === null || p === undefined) return '';
  const cls = pctCls(p, false, col.style).color;
  // Tier 2: the muted quality colours (+ .roster-tier2 row dimming). Style bands have no muted set.
  return r.percentile_tier === 'Tier 2' && !col.style ? cls + '-muted' : cls;
}
function homePlayerControls(){
  const g = homePlayerGroup(HOME.player.group), tier = homeTier();
  document.getElementById('home-player-group').value = g.name;
  document.querySelectorAll('#home-pos .view-btn').forEach(b => b.classList.toggle('active', b.dataset.pos === HOME.player.pos));
  document.querySelectorAll('#home-tier .view-btn').forEach(b => b.classList.toggle('active', b.dataset.tier === tier));
  document.getElementById('home-player-note').innerHTML = pctActive(HOME.year) ? ''
    : `<div class="explorer-sort-hint">${tier === '12'
        ? 'Early season: showing Tier 1+2 until more players qualify. Player percentiles and tints are off until then.'
        : 'Early season: player percentiles and tints are off until more players qualify.'}</div>`;
}
function homeRenderPlayers(){
  homePlayersYear();
  const P = HOME.players, el = document.getElementById('home-player-table');
  homePlayerControls();
  const tier = homeTier(), need = tier === '12' ? ['t1', 't2'] : ['t1'];
  if (need.some(k => !P[k])) {
    if (P.failed) { el.innerHTML = `<div class="empty-state">Could not load the player data.</div>`; return; }
    // another season's table is never left on screen under this season's header
    if (!el.querySelector('table') || el.dataset.year !== String(HOME.year)) el.innerHTML = `<div class="empty-state">Loading players…</div>`;
    const tok = ++P.token;
    homeLoadPlayers(need)
      .then(() => { if (tok === P.token && cTab === 'home') homeRenderPlayers(); })
      .catch(e => { if (tok === P.token) { P.failed = true; homeRenderPlayers(); } console.error(e); });
    return;
  }
  homeRenderLive();                           // the Tier 1 file may just have arrived (live line)
  const g = homePlayerGroup(HOME.player.group);
  if (!HOME.player.sort || !g.cols.some(c => c.key === HOME.player.sort.key)) HOME.player.sort = homeDefaultSort(g);
  const floor = HOME_FLOORS[HOME.player.sort.key];
  let rows = tier === '12' ? P.t1.concat(P.t2) : P.t1;
  rows = homeScoped(rows);
  if (HOME.player.pos !== 'all') rows = rows.filter(r => r.position === HOME.player.pos);
  if (floor) rows = rows.filter(r => floor.att(r) >= floor.min - 1e-9);
  renderLeaderboard(el, {
    rows, cols: g.cols, sort: HOME.player.sort, tie: {key:'bpm', dir:'desc'},
    n: HOME.player.n, pageSize: HOME_PAGE, maxRows: HOME_PLAYER_MAX,
    id: {label:'Player', html: r => `<div class="home-id" title="${(r.name + ' \u00b7 ' + r.team).replace(/"/g, '&quot;')}">`
      + `<span class="pf-link" onclick="homeOpenPlayer('${jsq(r.player_id)}','${jsq(r.name)}')">${r.name}</span>`
      + `<span class="home-sub"><span class="home-sub-link" onclick="homeOpenTeam('${jsq(r.team)}','players')">${r.team}</span>`
      + `${r.position ? ' \u00b7 ' + r.position : ''}</span></div>`},
    tint: homePlayerTint,
    pct: (r, c) => pctActive(HOME.year) ? lbPct(r, c) : null,     // early season: raw values only
    state: homeShotState,
    rowClass: r => r.percentile_tier === 'Tier 2' ? 'roster-tier2' : '',
    sortCaption: floor ? floor.cap : '',
    empty: 'No players match these filters. Try Tier 1+2 or another position.',
    capNote: total => `<div class="explorer-sort-hint" style="margin-top:8px">Top ${HOME_PLAYER_MAX} of ${total}. `
      + `<a class="pf-link" href="?tab=explorer" onclick="return homeToExplorer(event)">See all in the Player Explorer</a></div>`,
    onSort: homePlayerSort,
    onShow: n => { HOME.player.n = n; homeRenderPlayers(); syncURL('replace'); },
  });
  el.dataset.year = String(HOME.year);
  homeAlign();
}
function homePlayerSort(key){
  const g = homePlayerGroup(HOME.player.group), col = g.cols.find(c => c.key === key);
  const s = HOME.player.sort || homeDefaultSort(g);
  HOME.player.sort = s.key === key ? {key, dir: s.dir === 'asc' ? 'desc' : 'asc'}
                                   : {key, dir: col && col.asc ? 'asc' : 'desc'};
  homeRenderPlayers(); syncURL('replace');
}
function homeSetPlayerGroup(name){
  const g = homePlayerGroup(name);
  HOME.player.group = g.name; HOME.player.sort = homeDefaultSort(g); HOME.player.n = HOME_PAGE;
  homeGA('home_group', {panel:'players', group:g.name});
  homeRenderPlayers(); syncURL('replace');
}
function homeSetPos(pos){
  if (HOME.player.pos === pos) return;
  HOME.player.pos = pos; HOME.player.n = HOME_PAGE;
  homeGA('home_filter', {kind:'position', value:pos});
  homeRenderPlayers(); syncURL('replace');
}
function homeSetTier(t){
  if (homeTier() === t && HOME.player.tier) return;
  HOME.player.tier = t; HOME.player.n = HOME_PAGE;
  homeGA('home_filter', {kind:'tier', value:t});
  homeRenderPlayers(); syncURL('replace');
}
function homeOpenPlayer(pid, name){
  homeGA('home_click', {panel:'players', target:'player', name});
  openPlayerProfile(pid);
}
function homeToExplorer(e){
  if (e) e.preventDefault();
  switchTab('explorer', document.querySelector('.nav-tab[data-tab="explorer"]'));
  window.scrollTo(0, 0);
  return false;
}

// ── mobile: one panel at a time (Teams | Players), below 768px ─────────────────
const HOME_MQ = window.matchMedia('(max-width:768px)');
function homeSetView(v){
  if (HOME.view === v) return;
  HOME.view = v;
  homeRender(); syncURL('replace');
}

// ── one shared key, under the Level / Conference bar. Swatches carry the SAME classes as the cell
// tints (background:currentColor), so the key cannot drift from the cells.
const HOME_KEY_QUALITY = ['pct-poor', 'pct-below', 'pct-avg', 'pct-good', 'pct-elite'];
const HOME_KEY_STYLE = ['pct-slow', 'pct-slower', 'pct-avgpace', 'pct-faster', 'pct-fast'];   // low -> high
function homeKeyHtml(){
  const sw = cls => cls.map(c => `<i class="home-key-sw ${c}"></i>`).join('');
  return `<span class="home-key-item">${sw(HOME_KEY_QUALITY)}<span>Quality stats: poor to elite, by national percentile</span></span>`
    + `<span class="home-key-item"><span class="home-key-end">low</span>${sw(HOME_KEY_STYLE)}<span class="home-key-end">high</span><span>Style stats: not good or bad</span></span>`
    + `<span class="home-key-item"><i class="home-key-sw pct-elite-muted"></i><span>Faded: small sample</span></span>`
    + `<span class="home-key-item">The number under each stat is its national percentile (players: among Tier 1 players).</span>`;
}

// ── top strip + search ───────────────────────────────────────────────────────
// Headline + sub (season facts) + live line. The live line follows Level and Conference only,
// never the stat group, sort, view or tier; leaders use the leaderboard's own sort (ties: Adj EM).
function homeLeader(rows, col){
  return lbSort(rows.filter(x => x[col.key] !== null && x[col.key] !== undefined), [col],
                {key:col.key, dir: col.asc ? 'asc' : 'desc'}, {key:'adj_em', dir:'desc'})[0] || null;
}
function homeLiveFacts(){
  const rows = homeScoped(HOME.teams);
  const link = r => `<span class="pf-link" onclick="homeGoTeam('${jsq(r.team_name)}')">${r.team_name}</span>`;
  const where = HOME.filter.conf ? ` in ${HOME.filter.conf}`
    : ({power:' among Power teams', mid:' among Mid-Major teams'}[HOME.filter.scope] || '');
  const facts = [];
  const live = HOME.year === newestSeason();           // past seasons are final: past tense
  const a = homeLeader(rows, HC.adj_em), o = homeLeader(rows, HC.adj_oe), d = homeLeader(rows, HC.adj_de);
  if (a) facts.push(`${link(a)}${a.full_season_record ? ` (${a.full_season_record})` : ''} ${live ? 'leads' : 'led'} in Adj EM (${HC.adj_em.fmt(a.adj_em)})`);
  if (o) facts.push(`best offense: ${link(o)} (${HC.adj_oe.fmt(o.adj_oe)})`);
  if (d) facts.push(`best defense: ${link(d)} (${HC.adj_de.fmt(d.adj_de)})`);
  const unbeaten = rows.filter(r => { const w = hRecord(r); return w && w[0] > 0 && w[1] === 0; }).length;
  if (unbeaten > 0) facts.push(live ? `${unbeaten} unbeaten` : `${unbeaten} finished unbeaten`);
  // Top player: the Players panel's DEFAULT tier for the season (Tier 1 once percentiles are active,
  // else Tier 1+2), never the user's tier toggle. Omitted until the file(s) it needs are here.
  homePlayersYear();
  const P = HOME.players, ready = P.year === HOME.year;
  const defTier = pctActive(HOME.year) ? '1' : '12';
  const pool = !ready || !P.t1 ? null : defTier === '12' ? (P.t2 ? P.t1.concat(P.t2) : null) : P.t1;
  const p = pool ? lbSort(homeScoped(pool).filter(r => r.bpm !== null && r.bpm !== undefined), [PC.bpm],
                          {key:'bpm', dir:'desc'}, {key:'bpm', dir:'desc'})[0] : null;
  if (p) facts.push(`top player by BPM: <span class="pf-link" onclick="openPlayerProfile('${jsq(p.player_id)}')">${p.name}</span> (${p.team}, ${fmtSignE(p.bpm, 1)})`);
  const lead = live ? `Right now${where}: ` : `Final, ${yLabel(HOME.year)}${where}: `;
  return {html: facts.length ? lead + facts.join(' \u00b7 ') : '', a, o, d, unbeaten, p};
}
function homeRenderLive(){
  const el = document.querySelector('#home-intro .home-live');
  if (el && HOME.teams) { const h = homeLiveFacts().html; if (el.innerHTML !== h) el.innerHTML = h; }
}
function homeRenderStrip(){
  document.getElementById('home-intro').innerHTML = `<div class="home-headline">The ${yLabel(HOME.year)} season, ranked.</div>`
    + `<div class="home-sub-intro">Every D1 team and rotation player, ranked by efficiency, shooting, defense, rebounding, ball security and more: `
    + `${HOME.teams.length} programs, ${indexYears().length} seasons of data. Each cell shows the stat with its national percentile beneath it. `
    + `Click any team or player for the full profile.</div>`
    + `<div class="home-live">${homeLiveFacts().html}</div>`;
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

// ── player search: data/home_player_search_{Y}.json (pipeline p108), EVERY player of the season on
// screen, in file order Tier 1, Tier 2, then no-tier (each by minutes per game). No-tier players have
// no row in the Home tables: they are shown muted, labelled "Not ranked". The file is fetched on the
// first focus of the box (never at page load), once per season, and cached per season.
const homeFold = s => String(s).normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase()
  .replace(/[.'’]/g, '').replace(/\s+/g, ' ').trim();
const HOME_PS = {active:-1, matches:[], files:{}};      // files[year] = {rows} | {pending} | {failed}
function homePlayerSearchLoad(){           // first focus (or first keystroke) for the season on screen
  const y = HOME.year, f = HOME_PS.files[y];
  if (f && !f.failed) return;
  HOME_PS.files[y] = {pending:true};
  homeFetch(`data/home_player_search_${y}.json`)
    .then(p => { HOME_PS.files[y] = {rows: homeRecords(p).map(r => Object.assign(r, {fold: homeFold(r.name)}))}; })
    .catch(e => { HOME_PS.files[y] = {failed:true}; console.error(e); })
    .finally(() => { if (y === HOME.year && document.activeElement && document.activeElement.id === 'home-psearch') homePlayerSearchInput(); });
}
function homePlayerSearchReset(){          // season changed: the open list belonged to the old season
  HOME_PS.matches = []; HOME_PS.active = -1;
  const menu = document.getElementById('home-psearch-menu');
  if (menu) menu.style.display = 'none';
}
// Match quality first (name start, word start, inside), then the file's order.
function homePlayerSearchMatches(q){
  q = homeFold(q);
  const f = HOME_PS.files[HOME.year];
  if (!q || !f || !f.rows) return [];
  const scored = [];
  f.rows.forEach((r, i) => {
    const n = r.fold, at = n.indexOf(q);
    if (at < 0) return;
    const rank = at === 0 ? 0 : (n[at - 1] === ' ' || n[at - 1] === '-') ? 1 : 2;   // start, word start, inside
    scored.push([rank, i, r]);
  });
  scored.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  return scored.slice(0, 8).map(x => x[2]);
}
function homePlayerSearchInput(){
  const inp = document.getElementById('home-psearch'), menu = document.getElementById('home-psearch-menu');
  if (!inp.value.trim()) { menu.style.display = 'none'; return; }
  const f = HOME_PS.files[HOME.year];
  if (!f || !f.rows) {
    const failed = !!(f && f.failed);
    if (!f) homePlayerSearchLoad();
    menu.innerHTML = `<div class="mf-check-item home-ps-note">${failed ? 'Could not load the players.' : 'Loading...'}</div>`;
    menu.style.display = 'block'; return;
  }
  HOME_PS.matches = homePlayerSearchMatches(inp.value);
  HOME_PS.active = HOME_PS.matches.length ? 0 : -1;
  menu.innerHTML = HOME_PS.matches.length ? HOME_PS.matches.map((r, i) =>
      `<div class="mf-check-item home-ps-item${r.tier === 0 ? ' home-ps-unranked' : ''}${i === HOME_PS.active ? ' home-ps-active' : ''}" data-i="${i}">`
      + `<span class="home-ps-name">${r.name}</span><span class="home-sub">${r.team}${r.pos ? ' \u00b7 ' + r.pos : ''}`
      + `${r.tier === 0 ? '<span class="home-ps-tag"> \u00b7 Not ranked</span>' : ''}</span></div>`).join('')
    : `<div class="mf-check-item home-ps-note">No players match.</div>`;
  menu.style.display = 'block';
}
function homePlayerSearchMove(d){
  const n = HOME_PS.matches.length;
  if (!n) return;
  HOME_PS.active = (HOME_PS.active + d + n) % n;
  document.querySelectorAll('#home-psearch-menu .home-ps-item').forEach((el, i) => {
    el.classList.toggle('home-ps-active', i === HOME_PS.active);
    if (i === HOME_PS.active) el.scrollIntoView({block:'nearest'});
  });
}
function homePlayerSearchPick(i){
  const r = HOME_PS.matches[i];
  if (!r) return;
  const inp = document.getElementById('home-psearch');
  homeGA('home_search', {scope:'player', query_length: inp.value.length});   // length only, never the text
  inp.value = ''; document.getElementById('home-psearch-menu').style.display = 'none';
  inp.blur();
  openPlayerProfile(r.player_id);
}
function homeWirePlayerSearch(){
  const teamBox = document.querySelector('#tab-home .home-search');
  const col = document.createElement('div');
  col.className = 'home-searches';
  teamBox.parentNode.insertBefore(col, teamBox);
  col.appendChild(teamBox);                                     // the team search stays first, as it is
  const box = document.createElement('div');
  box.className = 'mf-dropdown-wrap home-search home-psearch';
  box.innerHTML = `<input type="text" id="home-psearch" class="mf-search-input" placeholder="Search players..." autocomplete="off" aria-label="Search players"/>`
    + `<div id="home-psearch-menu" class="mf-dropdown-menu" style="display:none"></div>`;
  col.appendChild(box);
  const inp = box.querySelector('input'), menu = box.querySelector('.mf-dropdown-menu');
  inp.addEventListener('focus', () => { homePlayerSearchLoad(); if (inp.value.trim()) homePlayerSearchInput(); });
  inp.addEventListener('input', homePlayerSearchInput);
  inp.addEventListener('keydown', e => {
    if (e.key === 'ArrowDown') { e.preventDefault(); homePlayerSearchMove(1); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); homePlayerSearchMove(-1); }
    else if (e.key === 'Enter') { if (HOME_PS.active >= 0 && menu.style.display !== 'none') homePlayerSearchPick(HOME_PS.active); }
    else if (e.key === 'Escape') menu.style.display = 'none';
  });
  menu.addEventListener('mousedown', e => {                  // mousedown: before the input's blur
    const it = e.target.closest('[data-i]'); if (it) { e.preventDefault(); homePlayerSearchPick(+it.dataset.i); }
  });
  inp.addEventListener('blur', () => { menu.style.display = 'none'; });
}

// ── wiring, render, routing ──────────────────────────────────────────────────
function homeGA(name, params){ gaEvent(name, params); }        // nav.js: skipped on local dev
function homeWire(){
  if (HOME.wired) return;
  HOME.wired = true;
  // the intro span (index.html) becomes a block container for headline / sub / live line
  const intro = document.getElementById('home-intro'), box = document.createElement('div');
  box.id = 'home-intro'; box.className = 'home-strip-text home-intro';
  intro.replaceWith(box);
  const key = document.createElement('div');
  key.id = 'home-key'; key.className = 'home-key-row'; key.innerHTML = homeKeyHtml();
  const bar = document.querySelector('#tab-home > .explorer-filters');
  bar.parentNode.insertBefore(key, bar.nextSibling);
  const yg = document.createElement('div');          // Season: first in the Level / Conference row
  yg.className = 'explorer-filter-group';
  const newest = newestSeason();
  yg.innerHTML = `<span class="selector-label">Season</span><select id="home-year" aria-label="Season" onchange="homeSetYear(this.value)">`
    + indexYears().map(y => `<option value="${y}">${yLabel(y)}${y === newest ? ' (current)' : ''}</option>`).join('') + `</select>`;
  bar.insertBefore(yg, bar.firstChild);
  const note = document.createElement('div');
  note.id = 'home-notice'; note.className = 'home-notice'; note.setAttribute('role', 'status'); note.style.display = 'none';
  bar.parentNode.insertBefore(note, key);
  document.getElementById('home-scope').innerHTML = HOME_SCOPES.map(([k, l]) =>
    `<button class="view-btn" data-scope="${k}" onclick="homeSetScope('${k}')">${l}</button>`).join('');
  document.getElementById('home-team-group').innerHTML =
    HOME_TEAM_GROUPS.map(g => `<option value="${g.name}">${g.name}</option>`).join('');
  const pl = document.getElementById('home-players');
  pl.className = '';
  pl.innerHTML = `<div class="explorer-filters">`
    + `<div class="explorer-filter-group"><span class="selector-label">Stat Group</span>`
    + `<select id="home-player-group" onchange="homeSetPlayerGroup(this.value)">`
    + HOME_PLAYER_GROUPS.map(g => `<option value="${g.name}">${g.name}</option>`).join('') + `</select></div>`
    + `<div class="explorer-filter-group"><span class="selector-label">Position</span><div id="home-pos" class="view-toggle" style="margin-bottom:0">`
    + HOME_POS.map(([k, l]) => `<button class="view-btn" data-pos="${k}" onclick="homeSetPos('${k}')">${l}</button>`).join('') + `</div></div>`
    + `<div class="explorer-filter-group"><span class="selector-label" style="display:flex;align-items:center;gap:4px">Tier `
    + `<span class="info-icon" onclick="toggleTip(event,this)">i<span class="tooltip">${HOME_TIER_TIP}</span></span></span>`
    + `<div id="home-tier" class="view-toggle" style="margin-bottom:0">`
    + HOME_TIERS.map(([k, l]) => `<button class="view-btn" data-tier="${k}" onclick="homeSetTier('${k}')">${l}</button>`).join('') + `</div></div>`
    // the early-season note sits UNDER the table, like the Teams panel's: it never shifts the table
    + `</div><div id="home-player-table"></div><div id="home-player-note"></div>`;
  const vt = document.createElement('div');
  vt.id = 'home-view-toggle'; vt.className = 'view-toggle home-view-toggle';
  vt.innerHTML = [['teams', 'Teams'], ['players', 'Players']].map(([k, l]) =>
    `<button class="view-btn" data-view="${k}" onclick="homeSetView('${k}')">${l}</button>`).join('');
  const panels = document.querySelector('#tab-home .home-panels');
  panels.parentNode.insertBefore(vt, panels);
  HOME_MQ.addEventListener('change', () => { if (HOME.rendered) homeRender(); });
  let alignFrame = 0;                          // header rows may wrap differently at a new width
  window.addEventListener('resize', () => { cancelAnimationFrame(alignFrame); alignFrame = requestAnimationFrame(homeAlign); });
  if (document.fonts) document.fonts.ready.then(() => homeAlign());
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
  homeWirePlayerSearch();
}
function homeRender(){
  if (!HOME.teams) return;
  HOME.rendered = true;
  homeRenderStrip(); homeRenderFilters();
  document.getElementById('home-year').value = String(HOME.year);
  const note = document.getElementById('home-notice');
  note.textContent = HOME.notice; note.style.display = HOME.notice ? '' : 'none';
  const mob = HOME_MQ.matches;
  document.querySelectorAll('#home-view-toggle .view-btn').forEach(b => b.classList.toggle('active', b.dataset.view === HOME.view));
  document.getElementById('home-teams').closest('section').classList.toggle('home-panel-off', mob && HOME.view !== 'teams');
  document.getElementById('home-players').closest('section').classList.toggle('home-panel-off', mob && HOME.view !== 'players');
  if (!mob || HOME.view === 'teams') homeRenderTeams();
  if (!mob || HOME.view === 'players') homeRenderPlayers();
}
// switchTab('home') -> lazy init. On the first load the URL's h_year decides the season.
// Renders only when NOT called by the router: during a route restore, homeApplyRoute renders once
// after applying the URL (rendering here as well built every table twice on a first load).
function initHome(){
  homeWire();
  if (!HOME.loading) {
    const {year, bad} = homeYearParam(new URLSearchParams(location.search));
    if (bad) HOME.notice = homeUnavailable();
    HOME.loading = homeLoad(year)
      .catch(e => { document.getElementById('home-teams').innerHTML = `<div class="empty-state">Could not load the team data.</div>`; console.error(e); });
  }
  if (!ROUTE.restoring) HOME.loading.then(() => { if (!HOME.rendered) homeRender(); else requestAnimationFrame(homeAlign); });
  return HOME.loading;
}
function goHome(){ switchTab('home', document.querySelector('.nav-tab[data-tab="home"]')); window.scrollTo(0, 0); }

// URL -> state (after switchTab). Missing params mean defaults, so Back restores exactly.
async function homeApplyRoute(params){
  const tok = ++HOME.loadToken;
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
  const pg = homePlayerGroup(params.get('hp_group') || 'Impact');
  HOME.player.group = pg.name;
  const [pk, pd] = String(params.get('hp_sort') || '').split(':');
  HOME.player.sort = pg.cols.some(c => c.key === pk) && ['asc', 'desc'].includes(pd) ? {key:pk, dir:pd} : homeDefaultSort(pg);
  const pn = params.get('hp_n');
  HOME.player.n = pn === 'all' ? Infinity : (parseInt(pn) > 0 ? parseInt(pn) : HOME_PAGE);
  HOME.player.tier = ['1', '12'].includes(params.get('hp_tier')) ? params.get('hp_tier') : null;
  HOME.player.pos = HOME_POS.some(([k]) => k === params.get('hp_pos')) ? params.get('hp_pos') : 'all';
  HOME.view = params.get('h_view') === 'players' ? 'players' : 'teams';
  const {year, bad} = homeYearParam(params);
  HOME.notice = bad ? homeUnavailable() : '';
  if (year !== HOME.year) { homeShowLoading(year); homePlayerSearchReset(); }
  try { await homeLoad(year); } catch (e) { console.error(e); }
  if (tok !== HOME.loadToken) return;               // a newer season switch / restore won
  homeCheckConf();
  homeRender();
}
// state -> URL (defaults omitted).
function homeRouteParams(p){
  const g = homeGroup(HOME.team.group), d = homeDefaultSort(g), s = HOME.team.sort || d;
  if (HOME.filter.scope !== 'all') p.set('h_scope', HOME.filter.scope);
  if (HOME.filter.conf) p.set('h_conf', HOME.filter.conf);
  if (g.name !== 'Overall') p.set('h_group', g.name);
  if (s.key !== d.key || s.dir !== d.dir) p.set('h_sort', `${s.key}:${s.dir}`);
  if (HOME.team.n !== HOME_PAGE) p.set('h_n', HOME.team.n === Infinity ? 'all' : String(HOME.team.n));
  const pg = homePlayerGroup(HOME.player.group), pd = homeDefaultSort(pg), ps = HOME.player.sort || pd;
  if (pg.name !== 'Impact') p.set('hp_group', pg.name);
  if (ps.key !== pd.key || ps.dir !== pd.dir) p.set('hp_sort', `${ps.key}:${ps.dir}`);
  if (HOME.player.n !== HOME_PAGE) p.set('hp_n', HOME.player.n === Infinity ? 'all' : String(HOME.player.n));
  if (HOME.player.tier) p.set('hp_tier', HOME.player.tier);
  if (HOME.player.pos !== 'all') p.set('hp_pos', HOME.player.pos);
  if (HOME.view !== 'teams') p.set('h_view', HOME.view);
  if (HOME.year && HOME.year !== newestSeason()) p.set('h_year', String(HOME.year));   // newest: no param
}

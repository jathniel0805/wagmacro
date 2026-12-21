"""Render a BoardView to a standalone HTML page.

No templating engine: the view model has already made every decision,
so this file only loops and substitutes. Swapping in Jinja or a React
page later means replacing this one module.
"""

from __future__ import annotations

from html import escape

from .viewmodel import (BoardView, CurrencyView, InPlayView, LinksView,
                        MarketsView, OutlookView, SessionsView, WatchCardView)

# Layout: a ranked summary strip over expanded per-currency rows — the
# order a trader scans in, summary before detail.
STYLE = """
:root{
  --bg:#0b0f14; --surface:#121820; --raised:#19212c; --line:#243041;
  --fg:#e6edf5; --muted:#8a99ad; --faint:#5d6b7e;
  --accent:#4cc3d9;
  --bull:#2fbf71; --bull-dim:#1d7a48; --bear:#e5484d; --bear-dim:#8f2b2e;
  --flat:#6b7a8d; --warn:#f2a03d;
  color-scheme:dark;
}
@media (prefers-color-scheme: light){
  :root:not([data-theme="dark"]){
    --bg:#f4f6f9; --surface:#ffffff; --raised:#eef2f7; --line:#d6dee9;
    --fg:#14202e; --muted:#5a6a7d; --faint:#8696a8;
    --accent:#0f7c91;
    --bull:#157f4c; --bull-dim:#9fd8bb; --bear:#c0272c; --bear-dim:#f0b4b6;
    --flat:#7a8899; --warn:#9a6212;
    color-scheme:light;
  }
}
:root[data-theme="light"]{
  --bg:#f4f6f9; --surface:#ffffff; --raised:#eef2f7; --line:#d6dee9;
  --fg:#14202e; --muted:#5a6a7d; --faint:#8696a8;
  --accent:#0f7c91;
  --bull:#157f4c; --bull-dim:#9fd8bb; --bear:#c0272c; --bear-dim:#f0b4b6;
  --flat:#7a8899; --warn:#9a6212;
  color-scheme:light;
}

*{box-sizing:border-box}
body{
  background:var(--bg); color:var(--fg); margin:0;
  font-family:"Archivo","Helvetica Neue",Arial,sans-serif;
  font-size:15px; line-height:1.5;
  -webkit-font-smoothing:antialiased;
}
.wrap{
  max-width:1100px; margin:0 auto;
  padding-left:max(16px, env(safe-area-inset-left, 0px));
  padding-right:max(16px, env(safe-area-inset-right, 0px));
  padding-block:28px 56px;
}
.mono{font-family:"IBM Plex Mono",ui-monospace,SFMono-Regular,Menlo,monospace;
      font-variant-numeric:tabular-nums}

/* ---- header ---- */
header{display:flex; flex-wrap:wrap; gap:14px 24px; align-items:baseline;
       padding-bottom:18px; border-bottom:1px solid var(--line)}
h1{font-size:clamp(22px,3.4vw,30px); font-weight:700; letter-spacing:-.015em;
   margin:0; text-wrap:balance}
.sub{color:var(--muted); font-size:13px; margin:0}
.meta{margin-left:auto; display:flex; gap:18px; flex-wrap:wrap;
      font-size:12px; color:var(--faint)}
.meta b{color:var(--muted); font-weight:500}

/* ---- banner ---- */
.banner{margin:20px 0 0; padding:13px 16px; border-radius:6px;
        border:1px solid var(--warn); background:color-mix(in srgb,var(--warn) 12%,transparent);
        color:var(--fg); font-size:13.5px; display:flex; gap:11px; align-items:flex-start}
.banner .tag{color:var(--warn); font-weight:700; letter-spacing:.07em;
             font-size:11px; padding-top:2px; white-space:nowrap}

.banner.stale{border-color:var(--bear);
              background:color-mix(in srgb,var(--bear) 12%,transparent)}
.banner.stale .tag{color:var(--bear)}

/* ---- ranked strip ---- */
.strip{display:grid; grid-template-columns:repeat(auto-fit,minmax(118px,1fr));
       gap:9px; margin:22px 0 30px}
.chip{background:var(--surface); border:1px solid var(--line); border-radius:7px;
      padding:12px 13px 11px; display:flex; flex-direction:column; gap:7px;
      border-left:3px solid var(--flat); color:inherit; text-decoration:none}
.chip:hover{border-color:var(--accent)}
.chip.strong-bull{border-left-color:var(--bull)}
.chip.bull{border-left-color:var(--bull-dim)}
.chip.bear{border-left-color:var(--bear-dim)}
.chip.strong-bear{border-left-color:var(--bear)}
.chip .code{font-weight:700; font-size:17px; letter-spacing:.02em}
.chip .score{font-size:25px; font-weight:600; line-height:1}
.chip.strong-bull .score,.chip.bull .score{color:var(--bull)}
.chip.strong-bear .score,.chip.bear .score{color:var(--bear)}
.chip.neutral .score{color:var(--flat)}
.chip .band{font-size:10px; letter-spacing:.09em; color:var(--muted)}

/* ---- rows ---- */
.row{background:var(--surface); border:1px solid var(--line); border-radius:8px;
     margin-bottom:11px; overflow:hidden}
.row > .head{display:flex; align-items:center; gap:14px; padding:14px 16px;
             flex-wrap:wrap}
.row .code{font-size:19px; font-weight:700; min-width:52px; letter-spacing:.02em}
.pill{font-size:10.5px; letter-spacing:.09em; font-weight:600; padding:4px 9px;
      border-radius:999px; border:1px solid var(--line); color:var(--muted);
      white-space:nowrap}
.pill.strong-bull,.pill.bull{color:var(--bull); border-color:var(--bull-dim)}
.pill.strong-bear,.pill.bear{color:var(--bear); border-color:var(--bear-dim)}
.flag{font-size:10.5px; letter-spacing:.06em; color:var(--warn);
      border:1px solid var(--warn); border-radius:999px; padding:3px 8px}
.total{margin-left:auto; font-size:27px; font-weight:600; line-height:1}
.total.up{color:var(--bull)} .total.down{color:var(--bear)}
.total.mid{color:var(--flat)}

.gauge{height:3px; background:var(--raised); position:relative}
.gauge i{position:absolute; top:0; bottom:0; width:2px; background:var(--accent)}
.gauge u{position:absolute; top:0; bottom:0; left:50%; width:1px;
         background:var(--line); text-decoration:none}

.components{display:grid; grid-template-columns:repeat(auto-fit,minmax(248px,1fr));
            gap:1px; background:var(--line)}
.cmp{background:var(--surface); padding:13px 16px 15px; min-width:0}
.cmp .top{display:flex; align-items:baseline; gap:9px; margin-bottom:5px}
.cmp .name{font-size:11px; letter-spacing:.08em; color:var(--muted); font-weight:600}
.cmp .val{font-size:15px; font-weight:600; margin-left:auto}
.cmp .val.up{color:var(--bull)} .cmp .val.down{color:var(--bear)}
.cmp .val.mid{color:var(--flat)}
.cmp .blurb{font-size:11.5px; color:var(--faint); margin:0 0 7px}
.cmp .reason{font-size:12.5px; color:var(--muted); margin:0}
.cmp .stale{display:inline-block; margin-top:7px; font-size:10px;
            letter-spacing:.06em; color:var(--warn)}
.note{padding:0 16px 14px; font-size:12.5px; color:var(--muted)}
.note b{color:var(--faint); font-weight:600; letter-spacing:.06em; font-size:10.5px}

/* ---- currency card: story ---- */
/* Cards land below the pinned jump bar; --jumph is its measured height. */
.row{scroll-margin-top:calc(var(--jumph, 48px) + 12px)}
.row .country{color:var(--muted); font-size:13px}
.bottom{padding:12px 16px 13px; font-size:14.5px; font-weight:500;
        border-top:1px solid var(--line); text-wrap:pretty}
.bottom b{font-size:10.5px; letter-spacing:.09em; color:var(--faint);
          font-weight:600; margin-right:8px}
.story{display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1fr);
       grid-template-areas:"why week" "watch week";
       grid-template-rows:auto 1fr;
       gap:1px; background:var(--line); border-top:1px solid var(--line)}
.story .a-why{grid-area:why} .story .a-week{grid-area:week}
.story .a-watch{grid-area:watch}
.story > div{background:var(--surface); padding:14px 16px 16px; min-width:0}
.story > .a-watch{padding-top:4px}
@media (max-width:760px){ .story > .a-watch{padding-top:14px} }
.lab{font-size:10.5px; letter-spacing:.1em; color:var(--faint); font-weight:600;
     margin:0 0 10px; display:flex; gap:10px; align-items:baseline}
.lab .tz{margin-left:auto; letter-spacing:.04em; font-weight:500}
.why{list-style:none; margin:0 0 18px; padding:0; display:flex;
     flex-direction:column; gap:12px}
.why li{min-width:0}
.why .t{font-weight:600; font-size:13.5px; margin:0 0 2px}
.why .d{color:var(--muted); font-size:12.5px; margin:0 0 2px}
.why .e{font-size:12.5px; margin:0; color:var(--fg)}
.why .e::before{content:"→ "; color:var(--accent)}
.watch{list-style:none; margin:0; padding:0; display:flex; flex-direction:column;
       gap:7px}
.watch li{font-size:12.5px; padding-left:20px; position:relative; min-width:0}
.watch li::before{content:"⚠"; position:absolute; left:0; top:0;
                  color:var(--warn)}
.events{list-style:none; margin:0; padding:0; display:flex; flex-direction:column;
        gap:11px}
.ev{min-width:0}
.ev .top{display:flex; gap:9px; align-items:baseline; flex-wrap:wrap}
.ev .dot{width:8px; height:8px; border-radius:50%; flex:none;
         border:1.5px solid var(--warn); transform:translateY(-1px)}
.ev.high .dot{background:var(--warn)}
.ev .when{font-size:12px; color:var(--muted); min-width:72px}
.ev .ttl{font-weight:600; font-size:13px; min-width:0}
.ev .fig{font-size:11.5px; color:var(--faint); margin:2px 0 0 17px}
.ev .imp{font-size:12px; margin:3px 0 0 17px; color:var(--muted)}
.ev .imp .up{color:var(--bull); font-style:normal}
.ev .imp .down{color:var(--bear); font-style:normal}
.ev .st{font-size:11.5px; margin:2px 0 0 17px; color:var(--faint)}
.ev .st .up{color:var(--bull); font-style:normal}
.ev .st .down{color:var(--bear); font-style:normal}
.flag.quiet{opacity:.75}
.ev.done .ttl,.ev.done .when{color:var(--faint)}
.legend{font-size:11px; color:var(--faint); margin-top:12px; display:flex;
        gap:14px; align-items:center}
.legend i{display:inline-block; width:8px; height:8px; border-radius:50%;
          border:1.5px solid var(--warn); margin-right:5px; font-style:normal}
.legend i.f{background:var(--warn)}
.empty{font-size:12.5px; color:var(--faint); margin:0}
.weeknote{margin:0 0 14px; font-size:13px; color:var(--muted)}
details.tech{border-top:1px solid var(--line)}
details.tech > summary{cursor:pointer; padding:10px 16px; font-size:11px;
        letter-spacing:.08em; color:var(--faint); font-weight:600;
        list-style:none}
details.tech > summary::-webkit-details-marker{display:none}
details.tech > summary::before{content:"▸ "; }
details.tech[open] > summary::before{content:"▾ "}
details.tech > summary .sc{letter-spacing:.02em; font-weight:500;
        margin-left:8px; color:var(--muted)}
@media (max-width:760px){
  .story{grid-template-columns:minmax(0,1fr);
         grid-template-areas:"why" "week" "watch"}
}
@media (max-width:460px){
  .strip{grid-template-columns:repeat(4,minmax(0,1fr)); gap:6px}
  .chip{padding:9px 9px 8px; gap:4px}
  .chip .code{font-size:14px}
  .chip .score{font-size:19px}
  .chip .band{font-size:8.5px; letter-spacing:.05em}
}

/* ---- events in play ---- */
.inplay{border-top:1px solid var(--line); padding:14px 16px 16px}
.themes{list-style:none; margin:0; padding:0; display:grid; gap:14px;
        grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr))}
.th{min-width:0; border-left:2px solid var(--accent); padding-left:11px}
.th .nm{font-weight:600; font-size:13.5px; margin:0}
.th .ss{font-size:11.5px; color:var(--faint); margin:1px 0 6px}
.th .ln{font-size:12.5px; margin:0 0 2px; color:var(--fg)}
.th .ln .up{color:var(--bull); font-style:normal}
.th .ln .down{color:var(--bear); font-style:normal}
.th .hl{font-size:12px; margin:6px 0 0; color:var(--muted); min-width:0;
        overflow-wrap:anywhere}
.th .hl a{color:var(--muted); text-decoration:underline;
          text-decoration-color:var(--line); text-underline-offset:2px}
.th .hl a:hover{color:var(--accent)}
.th .hl .hs{color:var(--faint); white-space:nowrap}
.soon{font-size:12px; color:var(--muted); margin:12px 0 0; overflow-wrap:anywhere}
.soon b{font-size:10.5px; letter-spacing:.09em; color:var(--faint);
        font-weight:600; margin-right:8px}
.more{font-size:11.5px; color:var(--faint); margin:10px 0 0}

/* ---- market sessions ---- */
.sess{margin:18px 0 22px; background:var(--surface); border:1px solid var(--line);
      border-radius:8px; padding:14px 16px 16px}
.ses-hd{display:flex; flex-wrap:wrap; gap:6px 14px; align-items:baseline;
        margin-bottom:10px}
.ses-hd b{font-size:10.5px; letter-spacing:.1em; color:var(--faint); font-weight:600}
.ses-hd .ses-clk{margin-left:auto; font-size:12px; color:var(--muted)}
.ses-row{display:grid; gap:8px;
         grid-template-columns:repeat(auto-fit,minmax(min(100%,200px),1fr))}
.ses-t{background:var(--raised); border:1px solid var(--line); border-radius:7px;
       padding:10px 12px; min-width:0}
.ses-t.on{border-color:var(--accent)}
.ses-nm{font-size:11px; letter-spacing:.09em; font-weight:600; color:var(--muted)}
.ses-t.on .ses-nm{color:var(--accent)}
.ses-cen{font-size:11px; color:var(--faint); margin:1px 0 0}
.ses-st{font-size:12px; color:var(--muted); margin:6px 0 0}
.ses-t.on .ses-st{color:var(--fg); font-weight:500}
.ses-hr{font-size:11px; color:var(--faint); margin:1px 0 0}
.ses-cc{display:flex; flex-wrap:wrap; gap:4px; margin-top:8px}
.ses-c{font-size:11.5px; padding:2px 6px; border-radius:4px; border:1px solid var(--line);
       background:var(--surface); color:var(--fg); text-decoration:none; white-space:nowrap}
a.ses-c:hover{border-color:var(--accent)}
.ses-c.up .v{color:var(--bull)} .ses-c.down .v{color:var(--bear)}
.ses-c.mid .v{color:var(--flat)}
.ses-c.wo{color:var(--faint); border-style:dashed}
.ses-c .lit{color:var(--warn); margin-left:3px}
.ses-w{margin-top:12px}
.ses-w .lab{margin-bottom:6px}
.ses-w ul{margin:0; padding-left:18px; font-size:12.5px; line-height:1.55}
.ses-next{font-size:12.5px; color:var(--muted); margin:10px 0 0; overflow-wrap:anywhere}
.ses-next b{font-size:10.5px; letter-spacing:.09em; color:var(--faint);
            font-weight:600; margin-right:8px}
.ses-key{font-size:11px; color:var(--faint); margin:8px 0 0}

/* ---- linked currencies ---- */
.links{border-top:1px solid var(--line); padding:14px 16px 16px}
.lk-grid{display:grid; gap:6px 14px; grid-template-columns:110px minmax(0,1fr);
         align-items:baseline}
.lk-k{font-size:11px; letter-spacing:.06em; color:var(--faint); font-weight:600}
.lk-v{min-width:0; display:flex; flex-direction:column; gap:4px}
.lk-i{font-size:12.5px; color:var(--muted); min-width:0; overflow-wrap:anywhere}
.lk-i .lk-c{color:var(--fg); font-weight:600; margin-right:6px}
.lk-i .lk-n{margin-right:8px}
.lk-i .lk-n.up{color:var(--bull)} .lk-i .lk-n.down{color:var(--bear)}
.lk-i .lk-s{color:var(--warn); margin-left:6px; white-space:nowrap}
.lk-none{font-size:12.5px; color:var(--faint)}
.lk-basis{font-size:11px; color:var(--faint); margin:10px 0 0}
.row.wcard .head{padding-bottom:12px}
.wo-pill{font-size:10.5px; letter-spacing:.09em; font-weight:600; padding:4px 9px;
         border-radius:999px; border:1px dashed var(--line); color:var(--faint)}
.watch-h{font-size:11px; letter-spacing:.1em; color:var(--faint); font-weight:600;
         margin:30px 0 10px}
@media (max-width:460px){ .lk-grid{grid-template-columns:minmax(0,1fr)} }

/* ---- risk mood and pairs monitor ---- */
.mkt{margin:0 0 22px; background:var(--surface); border:1px solid var(--line);
     border-radius:8px; padding:14px 16px 16px}
.mk-hd{display:flex; flex-wrap:wrap; gap:6px 14px; align-items:baseline; margin-bottom:10px}
.mk-hd b{font-size:10.5px; letter-spacing:.1em; color:var(--faint); font-weight:600}
.mk-hd .mk-r{margin-left:auto; font-size:12px; color:var(--muted)}
.mood-l{font-size:18px; font-weight:600}
.mood-l.up{color:var(--bull)} .mood-l.down{color:var(--bear)} .mood-l.mid{color:var(--flat)}
.mk-k{font-size:12px; color:var(--muted)}
.sig{display:grid; gap:8px; grid-template-columns:repeat(auto-fit,minmax(min(100%,160px),1fr))}
.sg{background:var(--raised); border:1px solid var(--line); border-radius:7px;
    padding:9px 11px; min-width:0}
.sg .n{font-size:10.5px; letter-spacing:.07em; color:var(--muted); font-weight:600}
.sg .v{font-size:14px; margin-top:3px; overflow-wrap:anywhere}
.sg .r{font-size:11.5px; margin-top:3px; color:var(--flat)}
.sg.up .r{color:var(--bull)} .sg.down .r{color:var(--bear)}
.mk-ctx{font-size:12px; color:var(--faint); margin:8px 0 0}
.mk-sw{display:flex; flex-wrap:wrap; gap:4px; align-items:baseline; margin-top:10px}
.mk-c{font-size:11.5px; padding:2px 7px; border-radius:4px; border:1px solid var(--line);
      background:var(--raised)}
.mk-c.up{color:var(--bull)} .mk-c.down{color:var(--bear)} .mk-c.mid{color:var(--flat)}
.mk-why{font-size:13px; line-height:1.55; margin:10px 0 0; max-width:80ch}
.mk-sum{display:flex; flex-wrap:wrap; gap:6px; margin-bottom:10px}
.mk-s{font-size:12px; padding:3px 8px; border-radius:4px; border:1px solid var(--line);
      background:var(--raised)}
.mk-s.il{color:var(--bull)} .mk-s.ag{color:var(--bear)} .mk-s.fl,.mk-s.nv{color:var(--flat)}
.mk-s.bg{color:var(--warn)}
.mon-w{overflow-x:auto}
.mon{width:100%; border-collapse:collapse; font-size:12.5px; min-width:640px}
.mon th{color:var(--faint); font-weight:600; text-align:left; padding:6px 8px;
        border-bottom:1px solid var(--line); font-size:10.5px; letter-spacing:.06em}
.mon td{padding:6px 8px; border-bottom:1px solid var(--raised); vertical-align:middle}
.mon .grp td{color:var(--faint); font-size:10.5px; letter-spacing:.08em; font-weight:600;
             padding-top:12px; border-bottom:none}
.mon .pc{font-weight:600; white-space:nowrap}
.mon .pc small{display:block; font-weight:400; color:var(--faint); font-size:10.5px}
.mon .up{color:var(--bull)} .mon .down{color:var(--bear)} .mon .mid{color:var(--flat)}
.mon .ex{color:var(--muted); min-width:160px}
.mon .ex.up b{color:var(--bull)} .mon .ex.down b{color:var(--bear)}
.st-b{font-size:11px; padding:2px 8px; border-radius:4px; white-space:nowrap;
      border:1px solid var(--line)}
.st-b.il{color:var(--bull); border-color:var(--bull-dim)}
.st-b.ag{color:var(--bear); border-color:var(--bear-dim)}
.st-b.fl,.st-b.nv{color:var(--flat)}
.rg{position:relative; height:6px; width:72px; background:var(--raised); border-radius:3px}
.rg i{position:absolute; top:-2px; width:3px; height:10px; background:var(--fg);
      border-radius:1px; margin-left:-1px}
.mk-foot{font-size:11px; color:var(--faint); margin:10px 0 0}

/* ---- outlook ---- */
.outlook{border-top:1px solid var(--line); padding:14px 16px 16px}
.ol-box{background:var(--raised); border:1px solid var(--line); border-radius:7px;
        padding:10px 12px}
.ol-h{display:flex; flex-wrap:wrap; gap:4px 10px; align-items:baseline}
.ol-lean{font-size:14px; font-weight:600}
.ol-lean.up{color:var(--bull)} .ol-lean.down{color:var(--bear)} .ol-lean.mid{color:var(--flat)}
.ol-rel{font-size:12px; color:var(--muted)}
.ol-ag{font-size:11px; padding:2px 7px; border-radius:4px; border:1px solid var(--line);
       color:var(--muted)}
.ol-why{margin:8px 0 0; padding-left:0; list-style:none; font-size:12.5px; line-height:1.55}
.ol-why li{display:flex; gap:6px; min-width:0}
.ol-why .a{flex:0 0 auto; width:14px}
.ol-why .a.up{color:var(--bull)} .ol-why .a.down{color:var(--bear)} .ol-why .a.mid{color:var(--faint)}
.ol-why b{font-weight:600; color:var(--fg)}
.ol-why span.t{min-width:0; overflow-wrap:anywhere; color:var(--muted)}
.ol-ifs{display:grid; grid-template-columns:repeat(auto-fit,minmax(min(100%,220px),1fr));
        gap:8px; margin-top:8px}
.ol-if{font-size:12px; line-height:1.5; padding:6px 8px; border-radius:6px;
       border:1px solid var(--line); color:var(--muted)}
.ol-note{font-size:12px; color:var(--warn); margin:8px 0 0}
.ol-disc{font-size:11px; color:var(--faint); margin:8px 0 0}

/* ---- pinned jump bar ----
   A slim copy of the strip, pinned to the top once the strip itself has
   scrolled away; hidden again when the strip is back in view. Starts
   hidden ("off"), so without the script the page is exactly as before. */
.jump{position:fixed; z-index:60; top:0; left:0; right:0;
      background:var(--surface); border-bottom:1px solid var(--line);
      padding-top:env(safe-area-inset-top, 0px);
      box-shadow:0 2px 10px rgba(0,0,0,.28);
      transition:transform .18s ease, visibility .18s}
.jump.off{transform:translateY(-100%); visibility:hidden; box-shadow:none}
.jump-in{max-width:1100px; margin:0 auto; display:flex; align-items:center; gap:10px;
         padding-left:max(16px, env(safe-area-inset-left, 0px));
         padding-right:max(16px, env(safe-area-inset-right, 0px));
         padding-block:7px}
.jump-l{font-size:10.5px; letter-spacing:.09em; color:var(--faint);
        font-weight:600; white-space:nowrap}
.jump-r{display:grid; grid-auto-flow:column; grid-auto-columns:minmax(0,104px);
        gap:6px; flex:1; min-width:0}
.jump a{display:flex; align-items:baseline; justify-content:center; gap:6px;
        min-width:0; padding:5px 6px; border:1px solid var(--line);
        border-left:3px solid var(--flat); border-radius:5px;
        background:var(--raised); color:var(--fg); text-decoration:none;
        font-size:13px; font-weight:700; letter-spacing:.02em}
.jump a .s{font-size:12.5px; font-weight:600; color:var(--flat)}
.jump a.strong-bull{border-left-color:var(--bull)}
.jump a.bull{border-left-color:var(--bull-dim)}
.jump a.bear{border-left-color:var(--bear-dim)}
.jump a.strong-bear{border-left-color:var(--bear)}
.jump a.strong-bull .s,.jump a.bull .s{color:var(--bull)}
.jump a.strong-bear .s,.jump a.bear .s{color:var(--bear)}
.jump a:hover{border-color:var(--accent)}
.jump a.on{border-color:var(--accent); box-shadow:inset 0 -2px 0 var(--accent)}
.jump a:focus-visible{outline:2px solid var(--accent); outline-offset:2px}
@media (max-width:560px){
  .jump-l{display:none}
  .jump-r{grid-auto-columns:minmax(0,1fr)}
}
@media (max-width:460px){
  .jump-in{padding-block:5px}
  .jump-r{gap:4px}
  .jump a{flex-direction:column; align-items:center; gap:0;
          padding:3px 2px; font-size:12px; line-height:1.2}
  .jump a .s{font-size:11.5px}
}
@media (prefers-reduced-motion: reduce){ .jump{transition:none} }

/* ---- back to top ---- */
.totop{position:fixed; z-index:50;
       right:calc(16px + env(safe-area-inset-right, 0px));
       bottom:calc(16px + env(safe-area-inset-bottom, 0px));
       width:44px; height:44px; border-radius:50%; display:flex;
       align-items:center; justify-content:center; font-size:20px; line-height:1;
       background:var(--surface); color:var(--fg); border:1px solid var(--line);
       text-decoration:none; box-shadow:0 2px 10px rgba(0,0,0,.28);
       transition:opacity .2s, visibility .2s}
.totop:hover{border-color:var(--accent); color:var(--accent)}
.totop:focus-visible{outline:2px solid var(--accent); outline-offset:2px}
.totop.hide{opacity:0; visibility:hidden}

/* ---- sources ---- */
.sources{margin-top:34px; padding-top:18px; border-top:1px solid var(--line)}
.sources h2{font-size:11px; letter-spacing:.1em; color:var(--muted);
            font-weight:600; margin:0 0 12px}
.src{display:flex; gap:12px; flex-wrap:wrap; align-items:baseline;
     font-size:12.5px; padding:7px 0; border-bottom:1px solid var(--line)}
.src .nm{font-weight:600; min-width:84px}
.src .st{font-size:10.5px; letter-spacing:.07em; padding:2px 7px;
         border-radius:999px; border:1px solid var(--line); color:var(--muted)}
.src .st.bad{color:var(--bear); border-color:var(--bear-dim)}
.src .dt{color:var(--faint); min-width:0; flex:1}
.foot{margin-top:22px; font-size:12px; color:var(--faint); max-width:68ch}
.foot p{margin:0 0 7px}
@media (max-width:460px){
  .total{margin-left:0; width:100%}
  .row .code{min-width:0}
}
"""


def _dir_class(value: int) -> str:
    return "up" if value > 0 else ("down" if value < 0 else "mid")


def _chip(c: CurrencyView) -> str:
    # Each chip jumps to its card — on a phone that is seven cards down.
    return (
        f'<a class="chip {c.band_class}" href="#{escape(c.code.lower())}">'
        f'<span class="code">{escape(c.code)}</span>'
        f'<span class="score mono">{escape(c.total_display)}</span>'
        f'<span class="band">{escape(c.band_label)}</span>'
        f"</a>"
    )


def _jump(currencies) -> str:
    """The pinned jump bar: the strip's currencies, same order and bands,
    one slim row. Each link jumps to the card, as the strip's chips do."""
    links = "".join(
        f'<a class="{escape(c.band_class)}" href="#{escape(c.code.lower())}" '
        f'data-c="{escape(c.code.lower())}" '
        f'title="{escape(c.code)} {escape(c.total_display)} &middot; '
        f'{escape(c.band_label)}">'
        f'<span>{escape(c.code)}</span>'
        f'<span class="s mono">{escape(c.total_display)}</span></a>'
        for c in currencies)
    return ('<nav class="jump off" id="jump" aria-label="Jump to a currency">'
            '<div class="jump-in"><span class="jump-l">JUMP TO</span>'
            f'<div class="jump-r">{links}</div></div></nav>')


# Shows the jump bar once the strip's bottom edge has scrolled above the
# top of the screen, and underlines the currency whose card is under the
# bar. One scroll/resize handler, throttled to one run per frame. It also
# publishes the bar's real height as --jumph, which the cards use for
# scroll-margin-top so a jump never lands under the bar.
_JUMP_JS = (
    '<script>(function(){var n=document.getElementById("jump"),'
    's=document.querySelector(".strip");if(!n||!s)return;'
    'var a=[].slice.call(n.querySelectorAll("a[data-c]"));'
    'var c=a.map(function(x){return document.getElementById(x.getAttribute("data-c"));});'
    'var t=0;function u(){t=0;var h=n.offsetHeight;'
    'document.documentElement.style.setProperty("--jumph",h+"px");'
    'var on=s.getBoundingClientRect().bottom<0;n.classList.toggle("off",!on);'
    'var k=-1,y=h+24;for(var i=0;i<c.length;i++){if(!c[i])continue;'
    'var r=c[i].getBoundingClientRect();if(r.top<=y&&r.bottom>y)k=i;}'
    'a.forEach(function(x,i){var m=on&&i===k;x.classList.toggle("on",m);'
    'if(m)x.setAttribute("aria-current","true");else x.removeAttribute("aria-current");});}'
    'function q(){if(!t)t=requestAnimationFrame(u);}'
    'window.addEventListener("scroll",q,{passive:true});'
    'window.addEventListener("resize",q);u();})();</script>'
)


def _arrows(text: str) -> str:
    """Escape, then colour the ▲ / ▼ so direction reads at a glance."""
    out = escape(text)
    out = out.replace("▲", '<em class="up">▲</em>')
    return out.replace("▼", '<em class="down">▼</em>')


def _why(c: CurrencyView) -> str:
    if not c.why:
        return ""
    items = "".join(
        f'<li><p class="t">{escape(w.title)}</p>'
        f'<p class="d">{escape(w.detail)}</p>'
        f'<p class="e">{escape(w.effect)}</p></li>'
        for w in c.why
    )
    return f'<p class="lab">WHY</p><ul class="why">{items}</ul>'


def _watch(c: CurrencyView) -> str:
    if not c.watch:
        return ""
    items = "".join(f"<li>{escape(w)}</li>" for w in c.watch)
    return (f'<p class="lab">WATCH BEFORE TRADING</p>'
            f'<ul class="watch">{items}</ul>')


def _events(c: CurrencyView, week_label: str) -> str:
    head = (f'<p class="lab">{escape(week_label)}'
            f'<span class="tz">Manila time</span></p>')
    if not c.events:
        return head + '<p class="empty">No high or medium impact releases.</p>'
    items = []
    for e in c.events:
        body = (f'<div class="top"><span class="dot"></span>'
                f'<span class="when mono">{escape(e.when)}</span>'
                f'<span class="ttl">{escape(e.title)}</span></div>'
                f'<div class="fig mono">{escape(e.figures)}</div>')
        if e.done:
            body += f'<div class="st">{_arrows(e.status)}</div>'
        elif e.up and e.down:
            body += (f'<div class="imp">{_arrows(e.up)}</div>'
                     f'<div class="imp">{_arrows(e.down)}</div>')
        items.append(f'<li class="ev {escape(e.impact)}'
                     f'{" done" if e.done else ""}">{body}</li>')
    legend = ('<div class="legend"><span><i class="f"></i>high</span>'
              '<span><i></i>medium</span>'
              '<span>▲▼ usual reaction, not a promise</span>'
              '<span>* result from an unofficial feed</span></div>')
    return head + f'<ul class="events">{"".join(items)}</ul>' + legend


def _inplay(c: CurrencyView) -> str:
    """Events in play: headlines matched to the rule book. Display only."""
    return _inplay_block(c.inplay)


def _inplay_block(p: InPlayView | None) -> str:
    if p is None:
        return ""
    head = ('<p class="lab">EVENTS IN PLAY'
            '<span class="tz">from today\'s headlines</span></p>')
    if not p.themes:
        body = ('<p class="empty">Nothing in play — no recent headline '
                'matched the rule book for this currency.</p>')
    else:
        items = []
        for t in p.themes:
            lines = "".join(
                f'<p class="ln" title="{escape(why)}">{_arrows(text)}</p>'
                for text, why in t.lines)
            heads = "".join(
                '<p class="hl">↳ '
                + (f'<a href="{escape(h.link)}" target="_blank" rel="noopener noreferrer">'
                   f'{escape(h.title)}</a>' if h.link else escape(h.title))
                + f' <span class="hs">— {escape(h.source)}, {escape(h.age)}</span></p>'
                for h in t.headlines)
            items.append(f'<li class="th"><p class="nm">{escape(t.name)}</p>'
                         f'<p class="ss">{escape(t.status)}</p>{lines}{heads}</li>')
        body = f'<ul class="themes">{"".join(items)}</ul>'
        if p.more:
            body += (f'<p class="more">+{p.more} more theme'
                     f'{"s" if p.more > 1 else ""} lit with older headlines.</p>')
    if p.coming_up:
        body += ('<p class="soon"><b>COMING UP</b>'
                 + " · ".join(escape(x) for x in p.coming_up) + '</p>')
    return f'<div class="inplay">{head}{body}</div>'


def _markets(mv: MarketsView | None) -> str:
    """Risk mood, then the pairs monitor. Display only."""
    if mv is None:
        return ""
    md, mo = mv.mood, mv.monitor
    sigs = "".join(
        f'<div class="sg {s.cls}"><div class="n">{escape(s.name)}</div>'
        f'<div class="v mono">{escape(s.value)}</div>'
        f'<div class="r">{escape(s.reading)}</div></div>'
        for s in md.signals)
    strength = "".join(
        f'<span class="mk-c mono {c}">{escape(code)} {escape(v)}</span>'
        for code, v, c in md.strength)
    strength = (f'<div class="mk-sw"><span class="mk-k">Strength today:</span>'
                f'{strength}</div>') if strength else ""
    arrow = {"up": "&#9650; ", "down": "&#9660; ", "mid": ""}[md.cls]
    mood = (
        '<section class="mkt" aria-label="Risk mood">'
        f'<div class="mk-hd"><b>RISK MOOD</b>'
        f'<span class="mood-l {md.cls}">{arrow}{escape(md.label)}</span>'
        f'<span class="mk-k">{escape(md.counts)}</span>'
        f'<span class="mk-r mono">{escape(mo.as_of)}</span></div>'
        f'<div class="sig">{sigs}</div>'
        f'<p class="mk-ctx">{escape(md.context)}</p>'
        f"{strength}"
        f'<p class="mk-why">{escape(md.sentence)}</p>'
        "</section>")

    def rowhtml(r) -> str:
        name = f"<small>{escape(r.name)}</small>" if r.name else ""
        note = f"<small>{escape(r.note)}</small>" if r.note else ""
        pos = (f'<div class="rg" title="where it sits in today\'s range">'
               f'<i style="left:{r.pos * 100:.0f}%"></i></div>') if r.pos is not None else ""
        return (f"<tr><td class=\"pc\">{escape(r.code)}{name}</td>"
                f'<td class="mono">{escape(r.price)}{note}</td>'
                f'<td class="mono {r.today_cls}">{escape(r.today)}</td>'
                f'<td><span class="st-b {r.status_cls}">{escape(r.status)}</span></td>'
                f'<td class="ex {r.expects_cls}">{_bold_arrow(r.expects)}</td>'
                f'<td class="mono {r.session_cls}">{escape(r.session)}</td>'
                f"<td>{pos}</td></tr>")

    body = "".join(
        f'<tr class="grp"><td colspan="7">{escape(title)}</td></tr>'
        + "".join(rowhtml(r) for r in rows)
        for title, rows in mo.groups)
    tally = "".join(f'<span class="mk-s {c} mono">{escape(lbl)} {n}</span>'
                    for lbl, n, c in mo.counts)
    if mo.biggest:
        tally += f'<span class="mk-s bg">{escape(mo.biggest)}</span>'
    missing = f'<p class="mk-foot">{escape(mo.missing)}</p>' if mo.missing else ""
    monitor = (
        '<section class="mkt" aria-label="Pairs monitor">'
        f'<div class="mk-hd"><b>PAIRS MONITOR &middot; 28 PAIRS, METALS AND OIL</b>'
        f'<span class="mk-r mono">{escape(mo.as_of)}</span></div>'
        f'<div class="mk-sum">{tally}</div>'
        '<div class="mon-w"><table class="mon"><thead><tr>'
        '<th>PAIR</th><th>PRICE</th><th>TODAY</th><th>STATUS</th>'
        f'<th>BOARD EXPECTS</th><th>{escape(mo.session_title)}</th>'
        "<th>DAY RANGE</th></tr></thead>"
        f"<tbody>{body}</tbody></table></div>"
        f"{missing}"
        '<p class="mk-foot">Today = since the 17:00 New York close. Flat = moved '
        "less than a quarter of its usual daily range. Board expects = base "
        "score against quote score (a gap of 2 or more). Prices: Yahoo Finance, "
        "unofficial, for testing; metals and oil are futures.</p>"
        "</section>")
    return mood + monitor


def _bold_arrow(text: str) -> str:
    """Bold the leading ▲/▼ so it takes the row's colour."""
    if text[:1] in ("▲", "▼"):
        return f"<b>{escape(text[:1])}</b>{escape(text[1:])}"
    return escape(text)


def _outlook(ov: OutlookView | None) -> str:
    """Possible lean for the coming hours. Display only; graded, never scored."""
    if ov is None:
        return ""
    arrow = {"up": "&#9650; ", "down": "&#9660; ", "mid": ""}[ov.cls]
    rel = f'<span class="ol-rel">into {escape(ov.release)}</span>' if ov.release else ""
    agree = f'<span class="ol-ag">{escape(ov.agree)}</span>' if ov.agree else ""
    why = "".join(
        f'<li><span class="a {cls}">{escape(a)}</span>'
        f'<span class="t"><b>{escape(name)}:</b> {escape(text)}</span></li>'
        for a, cls, name, text in ov.signals)
    ifs = ""
    if ov.ifs:
        ifs = '<div class="ol-ifs">' + "".join(
            f'<div class="ol-if">{_arrows(x)}</div>' for x in ov.ifs) + "</div>"
    note = f'<p class="ol-note">{escape(ov.note)}</p>' if ov.note else ""
    record = f" {escape(ov.record)}" if ov.record else ""
    return (
        '<div class="outlook"><p class="lab">OUTLOOK'
        f'<span class="tz">possible, not a prediction &middot; {escape(ov.window)}</span></p>'
        f'<div class="ol-box"><div class="ol-h"><span class="ol-lean {ov.cls}">'
        f'{arrow}{escape(ov.label)}</span>{rel}{agree}</div>'
        f'<ul class="ol-why">{why}</ul>{ifs}{note}'
        '<p class="ol-disc">Built from today&rsquo;s news, the calendar&rsquo;s '
        "forecast and the board&rsquo;s bias. Markets often do the opposite. "
        f"Not advice and not a signal.{record}</p></div></div>")


def _links(lv: LinksView | None) -> str:
    """Linked currencies. Display only."""
    if lv is None:
        return ""
    head = ('<p class="lab">LINKED CURRENCIES'
            '<span class="tz">how they have moved together</span></p>')
    if not lv.available:
        body = ('<p class="empty">Exchange-rate history is unavailable on this '
                'run — the links will return when the ECB rates load.</p>')
        if lv.spillover:
            body += (f'<div class="lk-grid" style="margin-top:8px">'
                     f'<span class="lk-k">SPILLOVER</span>'
                     f'<div class="lk-v"><span class="lk-i">{escape(lv.spillover)}'
                     f'</span></div></div>')
        return f'<div class="links">{head}{body}</div>'

    def items(xs, empty: str) -> str:
        if not xs:
            return f'<span class="lk-none">{escape(empty)}</span>'
        out = []
        for x in xs:
            note = f'<span class="lk-s">&#9888; {escape(x.note)}</span>' if x.note else ""
            why = f'<span>{escape(x.reason)}</span>' if x.reason else ""
            out.append(f'<span class="lk-i"><span class="lk-c mono">{escape(x.code)}</span>'
                       f'<span class="lk-n mono {x.cls}">{escape(x.value)}</span>'
                       f'{why}{note}</span>')
        return "".join(out)

    rows = [
        ("MOVES WITH", items(lv.with_, "No strong partner lately")),
        ("MOVES AGAINST", items(lv.against, "No strong opposite lately")),
    ]
    if lv.changed:
        rows.append(("LINK CHANGED", items(lv.changed, "")))
    rows.append(("SPILLOVER",
                 f'<span class="lk-i">{escape(lv.spillover)}</span>'))
    grid = "".join(f'<span class="lk-k">{k}</span><div class="lk-v">{v}</div>'
                   for k, v in rows)
    basis = (f'<p class="lk-basis">Correlation of daily strength against the '
             f'other nine currencies, {escape(lv.basis)}. +1 = always together, '
             f'&minus;1 = always opposite. Source: ECB. CNH uses the onshore '
             f'yuan rate (CNY).</p>')
    return f'<div class="links">{head}<div class="lk-grid">{grid}</div>{basis}</div>'


def _watch_card(w: WatchCardView) -> str:
    return (
        f'<section class="row wcard" id="{escape(w.code.lower())}">'
        f'<div class="head">'
        f'<span class="code">{escape(w.code)}</span>'
        f'<span class="country">{escape(w.country)}</span>'
        f'<span class="wo-pill">WATCH ONLY &middot; NOT SCORED</span>'
        f"</div>"
        f"{_inplay_block(w.inplay)}"
        f"{_outlook(w.outlook)}"
        f"{_links(w.links)}"
        f"</section>"
    )


def _row(c: CurrencyView, week_label: str = "THIS WEEK") -> str:
    flags = ""
    if c.derived:
        flags += '<span class="flag">DERIVED</span>'
    if c.degraded:
        quiet = " quiet" if c.flag_label != "DEGRADED" else ""
        flags += f'<span class="flag{quiet}">{escape(c.flag_label)}</span>'

    components = "".join(
        f'<div class="cmp">'
        f'<div class="top"><span class="name">{escape(cm.label)}</span>'
        f'<span class="val mono {_dir_class(cm.value)}">{escape(cm.display)}</span></div>'
        f'<p class="blurb">{escape(cm.blurb)}</p>'
        f'<p class="reason">{escape(cm.reason)}</p>'
        + (f'<span class="stale">{escape(cm.confidence.upper())}</span>'
           if cm.confidence else "")
        + "</div>"
        for cm in c.components
    )

    note = (f'<div class="note"><b>CONTEXT</b> &nbsp;{escape(c.note)}</div>'
            if c.note else "")

    # The plain-language story leads; the component scores that produce
    # it sit underneath, folded away but one tap from being checked.
    scores = " · ".join(f"{cm.label} {cm.display}" for cm in c.components)
    story = ""
    if c.bottom_line:
        story = (
            f'<div class="bottom"><b>BOTTOM LINE</b>{escape(c.bottom_line)}</div>'
            f'<div class="story">'
            f'<div class="a-why">{_why(c)}</div>'
            f'<div class="a-week">{_events(c, week_label)}</div>'
            f'<div class="a-watch">{_watch(c)}</div>'
            f'</div>'
            f'{_inplay(c)}'
            f'{_outlook(c.outlook)}'
            f'{_links(c.links)}'
        )
        detail = (f'<details class="tech"><summary>SCORE DETAIL'
                  f'<span class="sc mono">{escape(scores)}</span></summary>'
                  f'<div class="components">{components}</div>{note}</details>')
    else:
        detail = (f'{_inplay(c)}{_outlook(c.outlook)}{_links(c.links)}'
                  f'<div class="components">{components}</div>{note}')

    country = (f'<span class="country">{escape(c.country)}</span>'
               if c.country else "")

    return (
        f'<section class="row" id="{escape(c.code.lower())}">'
        f'<div class="head">'
        f'<span class="code">{escape(c.code)}</span>'
        f"{country}"
        f'<span class="pill {c.band_class}">{escape(c.band_label)}</span>'
        f"{flags}"
        f'<span class="total mono {_dir_class(c.total)}">{escape(c.total_display)}</span>'
        f"</div>"
        f'<div class="gauge"><u></u><i style="left:{c.bar_pct:.1f}%"></i></div>'
        f"{story}{detail}"
        f"</section>"
    )


# Mirrors explain.sessions.state_at and viewmodel._tile_status, so the
# strip keeps telling the time between hourly rebuilds. It only toggles
# classes and the hidden flag and writes textContent — never markup.
_SESSIONS_JS = (
    '<script>(function(){'
    'var d;try{d=JSON.parse(document.getElementById("ses-data").textContent);}'
    'catch(e){return;}'
    'var K=["asia","london","ny"];'
    'function dur(ms){var m=Math.max(0,Math.floor(ms/60000));'
    'if(m<60)return m+"m";var h=Math.floor(m/60);'
    'if(h<24)return h+"h "+(m%60)+"m";return Math.floor(h/24)+"d "+(h%24)+"h";}'
    'function tick(){var t=Date.now(),open=[],shut=null,i;'
    'for(i=0;i<d.c.length;i++){if(d.c[i].s<=t&&t<d.c[i].e)shut=d.c[i];}'
    'K.forEach(function(k){var el=document.getElementById("ses-"+k);if(!el)return;'
    'var st=el.querySelector(".ses-st"),hr=el.querySelector(".ses-hr");'
    'var cur=null,nx=null;d.w.forEach(function(w){if(w.k!==k)return;'
    'if(w.s<=t&&t<w.e)cur=w;else if(w.s>t&&(!nx||w.s<nx.s))nx=w;});'
    'if(cur){open.push(k);el.classList.add("on");'
    'st.textContent="OPEN \\u00b7 closes in "+dur(cur.e-t);hr.textContent=cur.sh+" \\u2013 "+cur.eh;}'
    'else{el.classList.remove("on");'
    'st.textContent=shut?"closed":(nx?"opens "+nx.sd+" \\u00b7 in "+dur(nx.s-t):"times unavailable");'
    'hr.textContent=nx?nx.sh+" \\u2013 "+nx.eh:"";}});'
    'var last=0;d.w.forEach(function(w){if(w.e>last)last=w.e;});'
    'var key=t>=last?"":shut?"closed":(open.indexOf("london")>=0&&open.indexOf("ny")>=0)?"overlap":'
    'open.indexOf("ny")>=0?"ny":open.indexOf("london")>=0?"london":'
    'open.indexOf("asia")>=0?"asia":"between";'
    'document.querySelectorAll(".ses-w").forEach(function(w){'
    'w.hidden=w.getAttribute("data-k")!==key;});'
    'var ro=document.getElementById("ses-reopen");'
    'if(ro&&shut)ro.textContent="Reopens "+shut.ed+" Manila (Sunday 17:00 New York)";'
    'var nu=document.getElementById("ses-next"),ev=null;'
    'for(i=0;i<d.ev.length;i++){if(d.ev[i].t>t){ev=d.ev[i];break;}}'
    'if(nu){nu.textContent=!key?"Session times are out of date \\u2014 the board has not updated":'
    'ev?ev.x+" \\u00b7 in "+dur(ev.t-t):"No more high-impact releases on this calendar";}'
    'var ck=document.getElementById("ses-clk");'
    'if(ck){try{ck.textContent=new Date(t).toLocaleString("en-GB",{timeZone:"Asia/Manila",'
    'weekday:"short",hour:"2-digit",minute:"2-digit",hour12:false})+" Manila";}catch(e){}}}'
    'tick();setInterval(tick,30000);})();</script>'
)


def _sessions(sv: SessionsView | None) -> str:
    if sv is None:
        return ""

    def chip(c) -> str:
        lit = f'<span class="lit">&bull;{c.lit}</span>' if c.lit else ""
        if c.cls == "wo":
            if c.href:
                return (f'<a class="ses-c wo mono" href="{escape(c.href)}" '
                        f'title="{escape(c.title)}">{escape(c.code)}</a>')
            return (f'<span class="ses-c wo mono" title="{escape(c.title)}">'
                    f"{escape(c.code)}</span>")
        return (f'<a class="ses-c {c.cls} mono" href="{escape(c.href)}" '
                f'title="{escape(c.title)}">{escape(c.code)} '
                f'<span class="v">{escape(c.display)}</span>{lit}</a>')

    tiles = "".join(
        f'<div class="ses-t{" on" if t.on else ""}" id="ses-{escape(t.key)}">'
        f'<div class="ses-nm">{escape(t.name)}</div>'
        f'<p class="ses-cen">{escape(t.centres)}</p>'
        f'<p class="ses-st mono">{escape(t.status)}</p>'
        f'<p class="ses-hr mono">{escape(t.hours)}</p>'
        f'<div class="ses-cc">{"".join(chip(c) for c in t.chips)}</div>'
        f"</div>"
        for t in sv.tiles)

    def items(w) -> str:
        out = []
        for i, item in enumerate(w.items):
            rid = ' id="ses-reopen"' if w.key == "closed" and i == 0 \
                and item.startswith("Reopens") else ""
            out.append(f"<li{rid}>{escape(item)}</li>")
        return "".join(out)

    watch = "".join(
        f'<div class="ses-w" data-k="{escape(w.key)}"{"" if w.shown else " hidden"}>'
        f'<div class="lab">{escape(w.title)}</div><ul>{items(w)}</ul></div>'
        for w in sv.watch)
    nxt = escape(sv.next_up) if sv.next_up else \
        "No more high-impact releases on this calendar"
    return (
        '<section class="sess" aria-label="Market sessions">'
        '<div class="ses-hd"><b>MARKET SESSIONS &middot; MANILA TIME</b>'
        '<span class="ses-clk mono" id="ses-clk"></span></div>'
        f'<div class="ses-row">{tiles}</div>'
        f"{watch}"
        f'<p class="ses-next"><b>NEXT HIGH-IMPACT</b>'
        f'<span id="ses-next">{nxt}</span></p>'
        '<p class="ses-key">Chips show each currency&rsquo;s bias and score; '
        '<span style="color:var(--warn)">&bull;n</span> = themes lit in Events '
        'in play. Dashed = watched, not scored. A session open is context, '
        'not a trade signal.</p>'
        f'<script type="application/json" id="ses-data">{sv.data_json}</script>'
        f"{_SESSIONS_JS}"
        "</section>"
    )


# Back-to-top button. Without the script it is a plain link to the top
# and always shown; with it, it appears after one screen of scrolling,
# glides up (jumps, for readers who ask for reduced motion), and clears a
# "#jpy" from the address so a reload does not land back on that card.
_TOTOP = (
    '<a class="totop" id="totop" href="#" aria-label="Back to top" '
    'title="Back to top">&#8593;</a>'
    '<script>(function(){var b=document.getElementById("totop");if(!b)return;'
    'function f(){b.classList.toggle("hide",window.scrollY<window.innerHeight);}'
    'f();window.addEventListener("scroll",f,{passive:true});'
    'b.addEventListener("click",function(e){e.preventDefault();'
    'var r=false;try{r=window.matchMedia("(prefers-reduced-motion: reduce)").matches;}'
    'catch(x){}'
    'window.scrollTo({top:0,behavior:r?"auto":"smooth"});'
    'try{if(location.hash)history.replaceState(null,"",location.pathname+location.search);}'
    'catch(x){}'
    'b.blur();});})();</script>'
)


def render(view: BoardView) -> str:
    banner = ""
    if view.banner:
        tag = "LIVE DATA UNAVAILABLE" if not view.live else "NOTICE"
        banner = (f'<div class="banner"><span class="tag">{tag}</span>'
                  f"<span>{escape(view.banner)}</span></div>")

    # Hidden unless the reader's clock is past the deadline the build
    # wrote in. Checked again every ten minutes for a page left open.
    stale = ""
    if view.stale_after_utc:
        stale = (
            f'<div class="banner stale" id="stale" hidden '
            f'data-deadline="{escape(view.stale_after_utc)}">'
            f'<span class="tag">OUT OF DATE</span>'
            f'<span>This board has not updated since {escape(view.updated_manila)} '
            f'Manila &mdash; the morning update did not run. Scores, news and '
            f'results may be stale.</span></div>'
            '<script>(function(){var el=document.getElementById("stale");'
            'if(!el)return;var d=Date.parse(el.getAttribute("data-deadline"));'
            'function check(){if(!isNaN(d)&&Date.now()>d){el.hidden=false;}}'
            'check();setInterval(check,600000);})();</script>'
        )

    sources = "".join(
        f'<div class="src"><span class="nm">{escape(s.name)}</span>'
        f'<span class="st{"" if s.ok else " bad"}">{escape(s.status.upper())}</span>'
        f'<span class="dt">{escape(s.detail)}</span></div>'
        for s in view.sources
    )

    return f"""<title>FX Macro Bias Board</title>
<meta name="claude:viewport-fit-sides" content="cover">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Archivo:wght@400;500;600;700&family=IBM+Plex+Mono:wght@400;500;600&display=swap">
<style>{STYLE}</style>
{_jump(view.currencies)}
<div class="wrap">
  <header>
    <div>
      <h1>FX Macro Bias Board</h1>
      <p class="sub">Bias, news and the reasons behind them &mdash; scored &minus;9 to &plus;9</p>
    </div>
    <div class="meta">
      <span><b>As of</b> {escape(view.as_of)}</span>
      <span><b>Updated</b> {escape(view.updated_manila)} Manila</span>
      <span><b>Method</b> v{escape(view.methodology_version)}</span>
    </div>
  </header>

  {stale}
  {banner}

  <div class="strip">{"".join(_chip(c) for c in view.currencies)}</div>

  {_sessions(view.sessions)}
  {_markets(view.markets)}

  {f'<p class="weeknote">{escape(view.week_note)}</p>' if view.week_note else ""}
  {"".join(_row(c, view.week_label) for c in view.currencies)}
  {('<p class="watch-h">WATCH ONLY &middot; NOT SCORED</p>'
    + "".join(_watch_card(w) for w in view.watch_cards)) if view.watch_cards else ""}

  <div class="sources">
    <h2>DATA PROVENANCE</h2>
    {sources}
    <div class="foot">
      <p>Each component scores &minus;3 to &plus;3 and the three are summed.
         A currency is marked STRONG at &plusmn;5 or beyond &mdash; a starting
         threshold, to be refitted once enough daily readings exist to show
         the real spread.</p>
      <p>USD carries a DERIVED flag because the CFTC publishes currency
         futures quoted against the dollar, so there is no USD contract to
         read. Its positioning is inferred from the other six.</p>
      <p>A component with no data scores zero and says so rather than
         reading as a neutral market. Context lines are judgement and never
         enter the total.</p>
      <p>The written explanations are built from the same numbers as the
         scores, never from outside commentary. Event reactions (&#9650;&#9660;)
         show how a currency usually responds to a release &mdash; markets
         do not always follow the textbook. A bias reading is a model, not
         a forecast.</p>
      <p>Events in play are the one part built from outside text: headlines
         from the central banks' own feeds and market news, matched to a
         fixed rule book of themes. Each line says how a currency usually
         reacts first, by direction only. They are shown, never scored.</p>
      <p>Market sessions follow each centre&rsquo;s own clock &mdash; Sydney
         08:00 to Tokyo 17:00, London 08:00&ndash;17:00 and New York
         08:00&ndash;17:00 local time &mdash; so daylight saving shifts the
         Manila hours automatically. The FX week runs Sunday 17:00 to Friday
         17:00 New York time. The things to watch are general guidance for
         each session, not signals.</p>
      <p>Linked currencies compare each currency&rsquo;s daily strength
         against the other nine over the last 20 trading days, from the
         ECB&rsquo;s euro reference rates (Source: ECB). A 60-day reading
         flags links that have recently changed. They describe the past
         month, not the next one, and are never scored. CHF, CNH and SGD
         are shown for context only.</p>
      <p>Risk mood and the pairs monitor read hourly prices from Yahoo
         Finance &mdash; an unofficial source used for testing &mdash; with
         the ECB&rsquo;s daily fixes as a fallback for the pairs. Gold, silver,
         oil and copper are futures, so their level sits a little apart from
         a broker&rsquo;s spot price. &ldquo;Board expects&rdquo; compares the
         two currencies&rsquo; scores; it is a description of the board, not a
         forecast, and nothing here is scored.</p>
      <p>Outlooks combine today&rsquo;s news themes, the next release&rsquo;s
         forecast against its previous figure, and the board&rsquo;s bias
         (risk mood for CHF). A lean shows only when two or more agree and
         none points the other way. Each morning&rsquo;s leans are archived
         and graded on the next ECB rates; the record is shown once 20 are
         graded. CHF, CNH and SGD news comes from the SNB, SCMP, the Straits
         Times and Business Times. Outlooks are possibilities, never
         predictions, and are never scored.</p>
    </div>
  </div>
</div>
{_TOTOP}
{_JUMP_JS}
"""

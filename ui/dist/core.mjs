// ShiftKey 账号页 —— 黑白极简，无 npm 构建。
// 平台通过 window.__kirocrew_modules 注入 React 实例，这里只用 createElement，
// 不碰 document.createElement / appendChild。颜色全部走主题变量。

import { t } from "./i18n.mjs";

const mods = (typeof window !== "undefined" && window.__kirocrew_modules) || {};
const React = mods.react || mods.React;
const h = React.createElement;
const { useState, useEffect, useCallback, useRef } = React;

const API = "/apps/shiftkey/api";
const RESTART_NOTICE = t("core144");
const CRON_NOTICE = t("core145");

const CSS = `
/* ShiftKey 侧边栏 v2。颜色只用 Kiro Crew 主题变量；窄屏默认，宽屏用 @media。 */
/* ---- 页面骨架 ---- */
.kf{box-sizing:border-box;max-width:980px;margin:0 auto;padding:20px 16px 40px;display:flex;flex-direction:column;gap:16px;font:13px/1.55 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei","Segoe UI",sans-serif;font-variant-numeric:tabular-nums;color:var(--text)}
.kf *,.kf-mask,.kf-modal,.kf-modal *{box-sizing:border-box}
.kf-head{display:flex;align-items:center;justify-content:space-between;gap:12px}
.kf-title{margin:0;font-size:20px;font-weight:600;letter-spacing:-.02em;line-height:1.3}
.kf-sub{margin-top:2px;font-size:12px;color:var(--muted)}
.kf-pills{display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin-top:8px}
.kf-ico{flex:none;display:inline-block;vertical-align:-2px}
.kf-spin{width:12px;height:12px;border:2px solid var(--bg-hover);border-top-color:var(--accent);border-radius:50%;display:inline-block;animation:kf-spin .8s linear infinite}
@keyframes kf-spin{to{transform:rotate(360deg)}}
@keyframes kf-pulse{0%,100%{opacity:1}50%{opacity:.45}}
@media (prefers-reduced-motion:reduce){
  .kf-spin,.kf-skel{animation:none}
  .kf-btn,.kf-chev{transition:none}
}
/* ---- 按钮 ---- */
.kf-btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;height:30px;padding:0 12px;border:0;border-radius:8px;background:var(--bg-hover);color:var(--text);font:inherit;font-size:12px;white-space:nowrap;text-decoration:none;cursor:pointer;transition:background .12s,opacity .12s}
.kf-btn:hover:not([disabled]){background:var(--border)}
.kf-btn[disabled]{opacity:.45;cursor:not-allowed}
.kf-btn.solid{background:var(--text);color:var(--card);font-weight:500}
.kf-btn.solid:hover:not([disabled]){background:var(--text);opacity:.85}
.kf-btn.quiet{background:transparent;color:var(--muted);padding:0 8px}
.kf-btn.quiet:hover:not([disabled]){background:var(--bg-hover);color:var(--text)}
.kf-btn.danger{background:var(--danger-subtle);color:var(--danger)}
.kf-btn.danger:hover:not([disabled]){background:var(--danger-subtle);opacity:.8}
.kf-btn.sm{height:24px;padding:0 9px;border-radius:6px}
.kf-btn:focus-visible,.kf-input:focus-visible,.kf-select:focus-visible,.kf-name-button:focus-visible,.kf-expander:focus-visible,.kf-grid-cell:focus-visible,.kf-link:focus-visible{outline:2px solid var(--accent);outline-offset:1px}
.kf-actions{display:flex;align-items:center;gap:6px;flex:none;flex-wrap:wrap}
.kf-toolbar{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
/* ---- 小标签 ---- */
.kf-pill{display:inline-flex;align-items:center;gap:4px;height:20px;padding:0 8px;border-radius:10px;font-size:11px;white-space:nowrap;background:var(--bg-hover);color:var(--muted)}
.kf-pill.good{color:var(--ok);background:var(--ok-subtle)}
.kf-pill.bad{color:var(--danger);background:var(--danger-subtle)}
.kf-pill.warn{color:var(--warn);background:var(--warn-subtle)}
.kf-pill.accent{color:var(--accent);background:var(--accent-subtle)}
.kf-badge,.kf-tag{display:inline-block;padding:0 6px;border-radius:4px;font-size:11px;line-height:18px;font-weight:400;white-space:nowrap;background:var(--bg-hover);color:var(--muted)}
.kf-tag{cursor:help}
.kf-dot{display:inline-block;width:7px;height:7px;flex:none;border-radius:50%;background:var(--border)}
.kf-dot.on{background:var(--ok)}
.kf-dot.warn{background:var(--warn)}
.kf-dot.bad{background:var(--danger)}
.kf-dot.off{background:var(--border)}
/* ---- 进度条 ---- */
.kf-bar{display:block;height:6px;border-radius:3px;background:var(--bg-hover);overflow:hidden}
.kf-bar-fill{display:block;height:100%;border-radius:3px;background:var(--accent)}
.kf-mini-bar{display:block;flex:1;min-width:28px;max-width:140px;height:4px;border-radius:2px;background:var(--bg-hover);overflow:hidden}
.kf-mini-bar>span{display:block;height:100%;border-radius:2px;background:var(--accent)}
.level-near .kf-mini-bar>span,.level-near .kf-bar-fill{background:var(--warn)}
.level-full .kf-mini-bar>span,.level-over .kf-mini-bar>span,.level-full .kf-bar-fill,.level-over .kf-bar-fill{background:var(--danger)}
.blocked .kf-mini-bar>span{background:var(--muted);opacity:.5}
/* ---- 提醒条 ---- */
.kf-reminders{display:flex;flex-direction:column;gap:6px}
.kf-reminder{display:flex;align-items:flex-start;gap:8px;padding:8px 12px;border-radius:10px;background:var(--bg-hover);font-size:12px;line-height:1.55}
.kf-reminder.warn{background:var(--warn-subtle);color:var(--warn)}
.kf-reminder.bad{background:var(--danger-subtle);color:var(--danger)}
.kf-reminder.info{background:var(--accent-subtle);color:var(--accent)}
.kf-reminder>.kf-ico{margin-top:2px}
.kf-reminder-body{flex:1;min-width:0;display:flex;flex-wrap:wrap;align-items:center;gap:2px 8px}
.kf-reminder .kf-btn{height:22px;padding:0 4px;background:transparent;color:inherit;text-decoration:underline;text-underline-offset:2px}
.kf-reminder .kf-btn:hover:not([disabled]){background:transparent;opacity:.75}
.kf-reminder-note{color:var(--muted)}
.kf-reminders+.kf-reminder{margin-top:-10px}
/* ---- 卡片：现在 / 下一个 ---- */
.kf-cards{display:grid;gap:12px;grid-template-columns:minmax(0,1fr)}
.kf-card{position:relative;padding:18px;border-radius:14px;background:var(--card);box-shadow:var(--shadow-sm)}
.kf-card-label{display:flex;align-items:center;flex-wrap:wrap;gap:6px 8px;font-size:11px;font-weight:600;letter-spacing:.06em;color:var(--muted)}
.kf-now{padding:20px 20px 18px;box-shadow:var(--shadow-md)}
.kf-now::before{content:"";position:absolute;left:0;top:18px;bottom:18px;width:3px;border-radius:0 3px 3px 0;background:var(--accent)}
.kf-now.level-near::before{background:var(--warn)}
.kf-now.level-full::before,.kf-now.level-over::before{background:var(--danger)}
.kf-next{display:flex;flex-direction:column;gap:10px;padding:14px 16px;background:var(--bg-accent);box-shadow:none}
.kf-who{display:flex;align-items:center;gap:10px}
.kf-who-name{flex:1;min-width:0;display:flex;align-items:baseline;gap:6px}
.kf-who-name b{font-size:13px;font-weight:600}
.kf-who-name span{font-size:12px;font-weight:400;color:var(--muted)}
.kf-hero-name{display:flex;align-items:center;flex-wrap:wrap;gap:6px 8px;margin-top:8px}
.kf-hero-name b{font-size:16px;font-weight:600;letter-spacing:-.01em}
.kf-big{margin:12px 0 10px;font-size:38px;font-weight:700;letter-spacing:-.03em;line-height:1.1}
.kf-big small{margin:0 4px;font-size:13px;font-weight:400;letter-spacing:0;color:var(--muted)}
.kf-now.level-near .kf-big{color:var(--warn)}
.kf-now.level-full .kf-big,.kf-now.level-over .kf-big{color:var(--danger)}
.kf-hero-note{margin-top:10px;display:flex;align-items:flex-start;gap:6px}
.kf-next-sub{display:flex;align-items:center;gap:10px;font-size:12px;color:var(--muted)}
.kf-next-sub .kf-bar{flex:1;max-width:120px;height:4px;border-radius:2px}
.kf-next-sub .kf-bar-fill{border-radius:2px}
.kf-next-empty{font-size:13px;font-weight:600;color:var(--muted)}
.kf-fine{font-size:11px;color:var(--muted);line-height:1.6}
.kf-pick-label{display:block;font-size:11px;color:var(--muted)}
.kf-credit-over{color:var(--danger)}
.kf-link{padding:0;border:0;background:none;color:var(--accent);font-size:inherit;text-decoration:none;cursor:pointer}
.kf-link:hover{text-decoration:underline}
.kf-warn{padding:8px 12px;border-radius:10px;background:var(--warn-subtle);color:var(--warn);font-size:12px;line-height:1.7}
.kf-skel{display:block;height:12px;border-radius:6px;background:var(--bg-hover);animation:kf-pulse 1.4s ease-in-out infinite}
.kf-skel.lg{height:36px;width:55%;border-radius:8px}
/* ---- Crew 邮箱 ---- */
.kf-linecard{display:flex;align-items:center;flex-wrap:wrap;gap:4px 12px;padding:0 4px;font-size:12px;color:var(--muted)}
.kf-crew-main{flex:1;min-width:200px}
.kf-crew-main b{margin:0 6px 0 2px;font-weight:500;color:var(--text)}
.kf-crew-main .kf-warn{margin-top:6px}
.kf-crew-credits{white-space:nowrap}
/* ---- 账号区 ---- */
.kf-table-section{display:flex;flex-direction:column;gap:12px}
.kf-sec{display:grid;grid-template-columns:minmax(0,1fr) auto;align-items:end;gap:6px 10px}
.kf-table-heading{display:block;min-width:0}
.kf-sec-title{display:flex;align-items:center;gap:8px;font-size:16px;font-weight:600}
.kf-count{padding:0 7px;border-radius:9px;background:var(--bg-hover);color:var(--muted);font-size:11px;font-weight:500;line-height:18px}
.kf-table-note{font-size:11px;color:var(--muted)}
.kf-pool-line{display:contents;font-size:12px;color:var(--muted)}
.kf-pool-line>span{grid-column:1/-1}
.kf-pool-line>.kf-btn{grid-column:2;grid-row:1}
.kf-pool-line b{color:var(--text);font-weight:600}
.kf-lg{display:inline-flex;align-items:center;gap:5px;margin-right:2px}
.kf-lg::before{content:"";width:7px;height:7px;border-radius:50%;background:var(--muted)}
.kf-lg.ok::before{background:var(--ok)}
.kf-lg.warn::before{background:var(--warn)}
.kf-lg.bad::before{background:var(--danger)}
.kf-lg.off::before{background:var(--border)}
.kf-filters{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.kf-search-wrap{position:relative;flex:1 1 100%;min-width:120px;display:flex;align-items:center}
.kf-search-wrap .kf-ico{position:absolute;left:9px;color:var(--muted);pointer-events:none}
.kf-search{height:30px;padding:0 10px 0 30px;border:0;background:var(--bg-hover)}
.kf-seg{display:inline-flex;gap:2px;padding:2px;border-radius:8px;background:var(--bg-hover)}
.kf-seg .kf-btn{height:26px;border-radius:6px;background:transparent;color:var(--muted)}
.kf-seg .kf-btn:not(.quiet){background:var(--card);color:var(--text);font-weight:500;box-shadow:var(--shadow-sm)}
.kf-table{border-radius:14px;background:var(--card);box-shadow:var(--shadow-sm)}
.kf-empty{display:flex;flex-direction:column;align-items:center;gap:10px;padding:36px 20px;text-align:center;font-size:12px;color:var(--muted)}
.kf-empty b{font-size:13px;font-weight:600;color:var(--text)}
.kf-empty-ring{width:48px;height:48px;display:grid;place-items:center;border-radius:50%;background:var(--bg-hover);color:var(--muted)}
.kf-empty-ring.bad{background:var(--danger-subtle);color:var(--danger)}
.kf-account{position:relative;padding:14px 16px}
.kf-account+.kf-account{border-top:1px solid var(--bg-hover)}
.kf-account:first-child{border-radius:14px 14px 0 0}
.kf-account:last-child{border-radius:0 0 14px 14px}
.kf-account:only-child{border-radius:14px}
.kf-account.cur{background:var(--bg-accent)}
.kf-account.prob{background:var(--danger-subtle)}
.kf-account.prob::before,.kf-account.hot::before{content:"";position:absolute;left:0;top:12px;bottom:12px;width:3px;border-radius:0 3px 3px 0;background:var(--danger)}
.kf-account.hot:not(.prob)::before{background:var(--warn)}
.kf-account-row{display:grid;gap:10px;grid-template-columns:minmax(0,1fr)}
.kf-account-head{display:flex;align-items:flex-start;gap:8px;min-width:0}
.kf-account-id{flex:1;min-width:0}
.kf-account-name{display:flex;align-items:center;flex-wrap:wrap;gap:4px 6px;min-width:0}
.kf-expander,.kf-name-button{padding:0;border:0;background:transparent;color:var(--text);font:inherit;cursor:pointer}
.kf-expander{display:grid;place-items:center;width:14px;height:20px;flex:none;color:var(--muted)}
.kf-chev{display:block;transition:transform .15s}
.kf-chev.open{transform:rotate(90deg)}
.kf-name-button{font-size:13px;font-weight:600;text-align:left;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.kf-mail{padding-left:20px;margin-top:1px;font-size:12px;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.kf-account-actions{position:relative;display:flex;align-items:center;gap:4px;flex:none}
.kf-cells{display:grid;gap:6px;grid-template-columns:minmax(0,1fr)}
.kf-grid-cell{display:grid;grid-template-columns:28px minmax(0,1fr) auto;align-items:center;gap:4px 10px;min-height:28px;padding:0;border:0;background:none;color:var(--text);font:inherit;font-size:12px;text-align:left;border-radius:6px}
button.kf-grid-cell{cursor:pointer}
.kf-grid-cell[disabled]{opacity:.5;cursor:not-allowed}
.kf-grid-cell.kf-cell-echo{display:none}
.kf-grid-cell.kf-cell-wide{grid-column:1/-1}
.kf-cell-rg{font-size:11px;color:var(--muted)}
.kf-grid-cell.current .kf-cell-rg{font-weight:600;color:var(--accent)}
.kf-cell-mid{min-width:0;display:flex;align-items:center;gap:8px}
.kf-cell-text{min-width:0;display:inline-flex;align-items:center;gap:4px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.level-near .kf-cell-text{color:var(--warn)}
.level-full .kf-cell-text,.level-over .kf-cell-text,.kf-grid-cell.expired .kf-cell-text{color:var(--danger)}
.kf-grid-cell.blocked:not(.expired) .kf-cell-text{color:var(--muted)}
.kf-cell-left{color:var(--muted);white-space:nowrap}
.kf-cell-act{display:flex;align-items:center;justify-content:flex-end;min-width:64px}
.kf-cell-switch{padding:2px 8px;border-radius:6px;color:var(--muted)}
button.kf-grid-cell:hover:not([disabled]) .kf-cell-switch{background:var(--bg-hover);color:var(--text)}
.kf-cell-current{display:inline-flex;align-items:center;gap:4px;padding:0 8px;border-radius:10px;background:var(--accent-subtle);color:var(--accent);font-size:11px;line-height:20px;white-space:nowrap}
.kf-account-details{display:grid;gap:10px;margin-top:12px;padding:12px 14px;border-radius:10px;background:var(--bg-accent);font-size:12px}
.kf-account.cur .kf-account-details,.kf-account.prob .kf-account-details{background:var(--card)}
.kf-detail-identity{display:flex;flex-wrap:wrap;gap:4px 18px;color:var(--muted)}
.kf-detail-identity b{margin-left:4px;font-weight:500;color:var(--text)}
.kf-detail-region{display:grid;gap:2px}
.kf-detail-title{display:flex;align-items:center;gap:6px;font-weight:600}
.kf-detail-error{color:var(--danger)}
.kf-mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px;color:var(--muted)}
/* ---- 行菜单 ---- */
.kf-menu{position:absolute;right:0;top:30px;min-width:150px;padding:4px;border-radius:10px;background:var(--card);box-shadow:var(--shadow-lg);z-index:30}
.kf-mi{display:flex;align-items:center;gap:8px;padding:7px 10px;border-radius:6px;font-size:12px;white-space:nowrap;cursor:pointer}
.kf-mi .kf-ico{color:var(--muted)}
.kf-mi:hover{background:var(--bg-hover)}
.kf-mi.danger,.kf-mi.danger .kf-ico{color:var(--danger)}
.kf-mi-sep{height:1px;margin:4px 6px;background:var(--bg-hover)}
/* ---- 更多面板：自动切换 / 通知 / 固定工具 ---- */
.kf-auto,.kf-alerts,.kf-update{display:grid;gap:10px;padding:16px 18px}
.kf-auto-head{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px}
.kf-pick{margin-top:2px}
.kf-pick-option{display:inline-flex;align-items:center;gap:6px;margin:6px 16px 0 0;font-size:12px;white-space:nowrap}
.kf-pick-option input,.kf-order-skip input{margin:0;accent-color:var(--accent)}
.kf-order-list{display:grid;gap:2px}
.kf-order-row{position:relative;display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:4px 10px;padding:8px;border-radius:10px}
.kf-order-row:hover{background:var(--bg-accent)}
.kf-order-row.cur{background:var(--accent-subtle)}
.kf-order-row.dragging{opacity:.4}
.kf-order-row.drop-above::before,.kf-order-row.drop-below::after{content:"";position:absolute;left:6px;right:6px;height:2px;border-radius:1px;background:var(--accent)}
.kf-order-row.drop-above::before{top:-1px}
.kf-order-row.drop-below::after{bottom:-1px}
.kf-order-handle{flex:none;color:var(--muted);letter-spacing:-2px;cursor:grab;user-select:none}
.kf-order-name{flex:1;min-width:120px;display:flex;align-items:center;flex-wrap:wrap;gap:4px 6px;font-weight:500}
.kf-order-skip{display:inline-flex;align-items:center;gap:5px;font-size:12px;color:var(--muted);white-space:nowrap;cursor:pointer}
.kf-feishu{display:grid;gap:8px;padding-top:10px;border-top:1px solid var(--bg-hover)}
.kf-fields{display:grid;gap:6px}
.kf-autolog{display:grid;gap:2px}
.kf-update-cmds{margin:0;padding:10px 12px;border-radius:8px;background:var(--bg-hover);font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:11px;white-space:pre-wrap;word-break:break-all;user-select:all}
.kf-more{padding:0}
.kf-foot{padding:4px;font-size:11px;line-height:1.9;color:var(--muted)}
.kf-foot code{padding:1px 5px;border-radius:4px;background:var(--bg-hover);font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:11px}
/* ---- 表单 ---- */
.kf-field{display:grid;gap:4px;margin-bottom:10px}
.kf-field span{font-size:11px;color:var(--muted)}
.kf-input,.kf-select{width:100%;height:32px;padding:0 10px;border:0;border-radius:8px;background:var(--bg-hover);color:var(--text);font:inherit;font-size:12px}
.kf-file{width:100%;font:inherit;font-size:12px;color:var(--text)}
.kf-hint{margin:-4px 0 10px;font-size:11px;color:var(--muted)}
.kf-err{margin:8px 0 0;font-size:12px;color:var(--danger)}
/* ---- 弹窗和提示：渲染在 .kf 外面，单独给字体 ---- */
.kf-mask{position:fixed;inset:0;z-index:50;display:grid;place-items:center;padding:14px;background:rgba(0,0,0,.34)}
.kf-modal{width:min(470px,100%);max-height:100%;overflow:auto;padding:22px 22px 18px;border-radius:16px;background:var(--card);box-shadow:var(--shadow-lg)}
.kf-modal,.kf-toast{font:13px/1.7 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei","Segoe UI",sans-serif;font-variant-numeric:tabular-nums;letter-spacing:.01em;color:var(--text)}
.kf-modal h3{display:flex;align-items:center;gap:12px;margin:0 0 10px;font-size:16px;font-weight:600;letter-spacing:-.01em}
.kf-modal p{margin:0 0 14px;font-size:12px;line-height:1.75;color:var(--muted)}
.kf-modal .kf-warn{margin:14px 0 0}
.kf-iconbadge{width:34px;height:34px;flex:none;display:grid;place-items:center;border-radius:50%;background:var(--bg-hover);color:var(--muted)}
.kf-iconbadge.warn{background:var(--warn-subtle);color:var(--warn)}
.kf-iconbadge.bad{background:var(--danger-subtle);color:var(--danger)}
.kf-iconbadge.accent{background:var(--accent-subtle);color:var(--accent)}
.kf-callout{display:flex;align-items:flex-start;gap:8px;margin-top:14px;padding:10px 12px;border-radius:10px;background:var(--bg-hover);font-size:12px;line-height:1.7;color:var(--muted)}
.kf-callout .kf-ico{margin-top:3px}
.kf-rowend{display:flex;justify-content:flex-end;flex-wrap:wrap;gap:8px;margin-top:18px}
.kf-rowstart{display:flex;gap:4px;margin:4px 0 10px -8px}
.kf-code{padding:14px 0;border-radius:12px;background:var(--bg-hover);font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:28px;font-weight:600;letter-spacing:.12em;text-align:center;user-select:all}
.kf-url,.kf-raw{padding:8px 10px;border-radius:8px;background:var(--bg-hover);font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:11px;word-break:break-all;color:var(--text)}
.kf-url{user-select:all;cursor:text}
.kf-raw{max-height:150px;overflow:auto;white-space:pre-wrap;color:var(--muted)}
.kf-wait{display:flex;align-items:center;gap:6px;font-size:12px;color:var(--muted)}
.kf-region{display:flex;align-items:center;justify-content:space-between;gap:16px;padding:12px 0;border-bottom:1px solid var(--bg-hover)}
.kf-region:last-child{border-bottom:0}
.kf-name{font-weight:500}
.kf-cur{display:inline-flex;align-items:center;gap:5px;font-size:12px;color:var(--ok)}
.kf-line{margin-top:6px;font-size:12px;color:var(--muted)}
.kf-line b{margin-left:4px;font-weight:500;color:var(--text)}
.kf-diag-row{display:flex;align-items:flex-start;gap:10px;padding:10px 0;line-height:1.6}
.kf-diag-row+.kf-diag-row{border-top:1px solid var(--bg-hover)}
.kf-diag-text{flex:1;min-width:0}
.kf-diag-label{font-weight:600}
.kf-diag-advice{margin-top:2px;font-size:11px;color:var(--muted)}
.kf-toast{position:fixed;left:50%;bottom:22px;z-index:60;display:flex;align-items:flex-start;gap:8px;max-width:min(560px,calc(100% - 28px));padding:10px 14px;border-radius:10px;background:var(--text);color:var(--card);font-size:12px;line-height:1.6;box-shadow:var(--shadow-lg);transform:translateX(-50%)}
.kf-toast .kf-ico{margin-top:3px}
.kf-toast.ok .kf-ico{color:var(--ok)}
.kf-toast.bad .kf-ico{color:var(--danger)}
/* ---- 没有登录的现在卡 ---- */
.kf-nologin{padding:4px 0 2px}
.kf-nologin-dash{margin:12px 0 6px;font-size:38px;font-weight:700;line-height:1;color:var(--border)}
.kf-nologin p{margin:6px 0 0;color:var(--muted)}
.kf-nologin .kf-actions{margin-top:14px}
.kf-empty .kf-actions{justify-content:center;margin-top:4px}
/* ---- 宽屏（≥720px，例如主区） ---- */
@media (min-width:720px){
  .kf{padding:28px 32px 56px}
  .kf-title{font-size:28px}
  .kf-cards{grid-template-columns:minmax(0,1.5fr) minmax(0,1fr);align-items:stretch}
  .kf-account{padding:16px 20px}
  .kf-account-row{grid-template-columns:minmax(200px,1fr) minmax(0,2.2fr);gap:20px;align-items:center}
  .kf-cells{grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:16px}
  .kf-modal{width:min(520px,100%)}
  .kf-search-wrap{flex:1 1 140px}
}
`;

function api(path, body) {
  const opt = { method: body ? "POST" : "GET" };
  if (body) {
    opt.headers = { "Content-Type": "application/json" };
    opt.body = JSON.stringify(body);
  }
  return fetch(API + path, opt)
    .then((r) => r.json().catch(() => ({ ok: false, msg: t("core146") })))
    .catch(() => ({ ok: false, msg: t("core147") }));
}

// ArrayBuffer -> base64。分块转字符，避免一次把整个数组铺给 String.fromCharCode。
const B64_CHUNK = 0x8000;
function toBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  for (let i = 0; i < bytes.length; i += B64_CHUNK) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + B64_CHUNK));
  }
  return btoa(binary);
}

// 线条图标：只用 createElement 画 svg，颜色跟文字走（currentColor）。
const ICON_PATHS = {
  check: "M5 12.5l4.5 4.5L19 7.5", alert: "M12 4l9 16H3L12 4zM12 10v4M12 17.5v.01", x: "M6 6l12 12M18 6L6 18",
  dots: "M5 12h.01M12 12h.01M19 12h.01", refresh: "M20 11a8 8 0 10-2.3 6.1M20 5v6h-6",
  chev: "M9 6l6 6-6 6", clock: "M12 7v5l3 2M12 21a9 9 0 100-18 9 9 0 000 18z",
  lock: "M7 11V8a5 5 0 0110 0v3M6 11h12v9H6z", minus: "M6 12h12", search: "M11 18a7 7 0 100-14 7 7 0 000 14zM20 20l-4-4",
  copy: "M9 9h10v11H9zM5 15V4h10", swap: "M7 7h12l-3-3M17 17H5l3 3", edit: "M4 20l4-1 11-11-3-3L5 16l-1 4z",
  trash: "M5 7h14M9 7V4h6v3M7 7l1 13h8l1-13", chart: "M4 20V4M4 20h16M8 15l4-5 3 3 4-6",
  note: "M5 4h14v12l-5 4H5zM9 9h6M9 13h3", eyeoff: "M3 12s3.5-6 9-6 9 6 9 6-3.5 6-9 6-9-6-9-6zM4 4l16 16",
  save: "M5 4h12l3 3v13H5zM8 4v5h7V4M8 20v-6h8v6", upload: "M12 16V4M7 9l5-5 5 5M5 20h14",
  download: "M12 4v12M7 11l5 5 5-5M5 20h14",
  globe: "M12 21a9 9 0 100-18 9 9 0 000 18zM3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18",
  pulse: "M3 12h4l3-7 4 14 3-7h4", bell: "M6 17V11a6 6 0 0112 0v6l2 2H4zM10 21h4",
  plus: "M12 5v14M5 12h14",
  user: "M12 12a4 4 0 100-8 4 4 0 000 8zM4 21a8 8 0 0116 0", info: "M12 21a9 9 0 100-18 9 9 0 000 18zM12 11v5M12 8v.01",
  cloudoff: "M4 4l16 16M8 8a5 5 0 00-1 9h10M18 17a4 4 0 00-1-7.8 5.5 5.5 0 00-5-3.2", stack: "M12 3l9 5-9 5-9-5 9-5zM3 13l9 5 9-5",
};
function Ico(props) {
  const size = props.s || 14;
  return h("svg", { className: "kf-ico", width: size, height: size, viewBox: "0 0 24 24", fill: "none",
    stroke: "currentColor", strokeWidth: 2, strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": "true" },
    h("path", { d: ICON_PATHS[props.n] }));
}

// 弹窗标题：圆形图标 + 文字。图标放在 h3 里面，h3 的文字不变。
function modalTitle(icon, tone, text) {
  return h("h3", null, h("span", { className: "kf-iconbadge " + tone }, h(Ico, { n: icon, s: 18 })), text);
}

function Btn(props) {
  const { solid, quiet, danger, sm, i, children, ...rest } = props;
  const cls = "kf-btn" + (solid ? " solid" : "") + (quiet ? " quiet" : "") + (danger ? " danger" : "") + (sm ? " sm" : "");
  return h("button", Object.assign({ className: cls, type: "button" }, rest), i ? h(Ico, { n: i }) : null, children);
}

function Modal(props) {
  const { onClose } = props;
  useEffect(() => {
    if (typeof document === "undefined") return undefined;
    const onKey = (e) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);
  return h("div", { className: "kf-mask", onMouseDown: (e) => { if (e.target === e.currentTarget) onClose(); } },
    h("div", { className: "kf-modal", role: "dialog", "aria-modal": "true" }, props.children));
}
function Field(props) {
  return h("label", { className: "kf-field" },
    h("span", null, props.label),
    props.children);
}

const fmtN = (n) => Number(n).toLocaleString("zh-CN", { maximumFractionDigits: 0 });
function fmtSeen(ts) {
  const d = new Date(ts * 1000);
  const p = (x) => String(x).padStart(2, "0");
  return p(d.getMonth() + 1) + "-" + p(d.getDate()) + " " + p(d.getHours()) + ":" + p(d.getMinutes());
}

export {
  React, h, useState, useEffect, useCallback, useRef,
  CSS, RESTART_NOTICE, CRON_NOTICE, api, toBase64,
  Btn, Ico, modalTitle, Modal, Field, fmtN, fmtSeen,
};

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
/* ---- 页头和按钮 ---- */
.kf{margin:0 auto;font:13px/1.55 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums;color:var(--text)}
.kf-head{display:flex;justify-content:space-between;flex-wrap:wrap}
.kf-title{margin:0;line-height:1.3}
.kf-sub{color:var(--muted)}
.kf-pills{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
/* ---- 标签和小块 ---- */
.kf-pill{display:inline-flex;align-items:center;gap:6px;height:22px;padding:0 9px;border-radius:6px;font-size:12px;white-space:nowrap;background:var(--bg-hover);color:var(--muted)}
.kf-pill.good{color:var(--ok);background:var(--ok-subtle)}
.kf-pill.bad{color:var(--danger);background:var(--danger-subtle)}
.kf-pill.warn{color:var(--warn);background:var(--warn-subtle)}
.kf-toolbar{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.kf-toolbar .grow{flex:1}
.kf-toolbar .kf-btn:not(.quiet){font-weight:500}
.kf-actions{display:flex;align-items:center;gap:6px;flex:none}
.kf-btn{font:inherit;font-size:12px;padding:0 11px;border:1px solid var(--border);background:var(--card);color:var(--text);cursor:pointer;white-space:nowrap}
.kf-btn:hover:not([disabled]){background:var(--bg-hover)}
.kf-btn[disabled]{opacity:.4;cursor:not-allowed}
.kf-btn.solid{background:var(--text);color:var(--card);border-color:var(--text);font-weight:500}
.kf-btn.solid:hover:not([disabled]){opacity:.86;background:var(--text)}
.kf-btn.quiet{border-color:transparent;background:transparent;color:var(--muted);padding:0 7px}
.kf-btn.quiet:hover:not([disabled]){background:var(--bg-hover);color:var(--text)}
.kf-busy{display:inline-flex;align-items:center;gap:5px;font-size:12px;color:var(--muted);margin-right:2px;white-space:nowrap}
.kf-busy .pulse{width:6px;height:6px;border-radius:50%;background:var(--warn)}
/* ---- 表单 ---- */
.kf-region>div:first-child{min-width:0}
.kf-dot{display:inline-block;width:6px;height:6px;border-radius:50%;background:var(--border)}
.kf-dot.on{background:var(--ok)}
.kf-name{font-weight:500}
.kf-tag{display:inline-block;margin-left:6px;padding:0 5px;border-radius:6px;font-size:11px;line-height:16px;font-weight:400;vertical-align:1px;background:var(--bg-hover);color:var(--muted);cursor:help}
.kf-bad{color:var(--danger)}
.kf-region{display:flex;align-items:center;justify-content:space-between;border-bottom:1px solid var(--border)}
.kf-region:last-child{border-bottom:none}
/* ---- 卡片 ---- */
.kf-mail{color:var(--muted);font-size:12px;margin-top:1px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:260px}
.kf-mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;color:var(--muted)}
.kf-cur{font-size:12px;color:var(--ok);display:inline-flex;align-items:center;gap:5px}
/* ---- 列表和表格 ---- */
.kf-cellacts{display:flex;align-items:center;gap:4px;justify-content:flex-end;position:relative}
/* ---- 弹窗和提示 ---- */
.kf-menu{position:absolute;right:0;top:30px;min-width:136px;background:var(--card);border:1px solid var(--border);border-radius:8px;padding:4px;z-index:30;box-shadow:var(--shadow-md)}
.kf-mi{padding:7px 9px;font-size:12px;border-radius:5px;cursor:pointer;white-space:nowrap}
.kf-mi:hover{background:var(--bg-hover)}
.kf-mi.danger{color:var(--danger)}
.kf-empty{text-align:center;color:var(--muted);font-size:12px}
.kf-foot{color:var(--muted);font-size:11px}
.kf-foot code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;background:var(--bg-hover);border-radius:4px;padding:1px 5px}
.kf-toast{position:fixed;left:50%;bottom:22px;transform:translateX(-50%);z-index:60;background:var(--text);color:var(--card);font-size:12px;padding:9px 14px;border-radius:7px;max-width:min(560px,92vw);line-height:1.6}
.kf-mask{position:fixed;inset:0;background:rgba(0,0,0,.34);display:grid;place-items:center;z-index:50;padding:18px}
.kf-modal{background:var(--card);border:1px solid var(--border);width:min(470px,94vw);box-shadow:var(--shadow-lg)}
.kf-modal h3{font-weight:600}
.kf-modal p{font-size:12px;color:var(--muted)}
.kf-field{display:block;margin-bottom:10px}
.kf-field span{display:block;font-size:11px;color:var(--muted);margin-bottom:4px}
.kf-input,.kf-select{width:100%;box-sizing:border-box;height:30px;padding:0 9px;font:inherit;font-size:12px;border:1px solid var(--border);border-radius:8px;background:var(--card);color:var(--text)}
.kf-input:focus,.kf-select:focus{outline:none;border-color:var(--text)}
.kf-file{width:100%;font:inherit;font-size:12px;color:var(--text)}
.kf-hint{font-size:11px;color:var(--muted);margin:-4px 0 10px}
.kf-code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:28px;letter-spacing:.1em;text-align:center;padding:12px 0 6px;user-select:all}
.kf-url{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11px;word-break:break-all;color:var(--text);background:var(--bg-hover);border-radius:6px;padding:7px 9px;user-select:all;-webkit-user-select:all;cursor:text}
.kf-rowstart{display:flex;gap:4px;margin:4px 0 10px -7px}
.kf-raw{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11px;color:var(--muted);background:var(--bg-hover);border-radius:6px;padding:8px;max-height:150px;overflow:auto;white-space:pre-wrap}
.kf-wait{display:flex;align-items:center;gap:6px;font-size:12px;color:var(--muted)}
.kf-warn{font-size:11px;color:var(--muted);background:var(--bg-hover);border-radius:6px;padding:8px 10px;line-height:1.6;margin-bottom:12px}
.kf-err{font-size:12px;color:var(--danger);margin:8px 0 0}
.kf-rowend{display:flex;justify-content:flex-end;gap:6px;margin-top:14px}
.kf-cards{display:grid}
/* ---- 窄屏 @media ---- */
@media (max-width:640px){
  .kf-cards{grid-template-columns:minmax(0,1fr)}
}
.kf-card{border:1px solid var(--border);background:var(--card)}
.kf-card-label{color:var(--muted);display:flex;align-items:center}
.kf-badge{display:inline-block;padding:0 7px;border-radius:6px;font-size:11px;line-height:18px;background:var(--bg-hover);color:var(--text)}
.kf-big{font-variant-numeric:tabular-nums}
.kf-big small{color:var(--muted);margin-left:4px}
.kf-stats{font-size:12px;color:var(--muted)}
.kf-stats b{color:var(--text);font-weight:500;margin-left:4px;font-variant-numeric:tabular-nums}
.kf-credit-over{color:var(--danger)}
.kf-fine{font-size:11px;color:var(--muted)}
.kf-link{color:var(--accent);text-decoration:none}
.kf-link:hover{text-decoration:underline}
.kf-bar{background:var(--bg-hover)}
.kf-bar-fill{height:100%}
.kf-modal,.kf-toast{font:13px/1.7 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums;letter-spacing:.01em}
/* 弹窗和提示渲染在 .kf 外面，原来继承了主题的等宽字体，字挤成一团。这里单独给字体和行距。 */
.kf-modal{padding:24px 24px 20px;border-radius:12px}
.kf-modal h3{font-size:16px;margin:0 0 8px;letter-spacing:-.01em}
.kf-modal p{margin:0 0 18px;line-height:1.75}
.kf-modal .kf-warn{margin:14px 0 0;padding:10px 12px;line-height:1.7}
.kf-modal .kf-rowend{margin-top:20px}
.kf-region{padding:16px 0;gap:16px}
.kf-region .kf-name{font-size:13px;line-height:1.4}
.kf-region .kf-mail{margin-top:3px;font-size:12px;max-width:none;white-space:normal;line-height:1.6}
.kf-region .kf-line{margin-top:6px;font-size:12px;line-height:1.7;color:var(--muted)}
.kf-region .kf-line b{color:var(--text);font-weight:500;font-variant-numeric:tabular-nums}
.kf-card-label{gap:8px;line-height:1.8}
.kf-stats{display:flex;flex-wrap:wrap;gap:6px 22px;margin-top:14px}
.kf-fine{margin-top:12px}
.kf-pills{margin-top:12px}
.kf-toolbar{margin:22px 0 16px}
.kf-foot{margin-top:26px;line-height:2}
.kf{max-width:960px;padding:36px 28px 72px}
/* ---- 主流产品版式：页头 + 三张概览卡 + 账号列表 ---- */
.kf-head{align-items:center;gap:16px}
.kf-title{font-size:28px;font-weight:700;letter-spacing:-.025em}
.kf-sub{font-size:13px;margin-top:4px}
.kf-head>.kf-btn{height:34px;padding:0 16px;font-size:13px;border-radius:8px}
.kf-btn{height:32px;border-radius:8px}
.kf-cards{grid-template-columns:minmax(0,1.7fr) minmax(0,1fr) minmax(0,1fr);gap:16px;margin-top:26px}
@media (max-width:760px){
  .kf-cards{grid-template-columns:minmax(0,1fr)}
}
.kf-card{border-radius:12px;padding:22px 24px;box-shadow:var(--shadow-sm)}
.kf-card-label{font-size:12px;font-weight:500}
.kf-big{font-size:28px;font-weight:700;letter-spacing:-.03em;margin-top:12px;line-height:1.15}
.kf-big small{font-size:13px;font-weight:400;letter-spacing:0}
.kf-big.kf-big-sm{font-size:20px;line-height:1.4;letter-spacing:-.01em}
.kf-bar{overflow:hidden;height:6px;border-radius:3px;margin-top:18px}
.kf-bar-fill{background:var(--accent);border-radius:3px}
.kf-sec{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin:36px 0 14px}
.kf-sec-title{font-size:16px;font-weight:600;display:flex;align-items:center;gap:8px}
.kf-count{font-size:12px;font-weight:500;padding:0 8px;line-height:20px;border-radius:6px;background:var(--bg-hover);color:var(--muted)}
.kf-list{border:1px solid var(--border);border-radius:12px;background:var(--card);box-shadow:var(--shadow-sm)}
.kf-acc{display:flex;align-items:center;gap:18px;padding:18px 22px;border-bottom:1px solid var(--border)}
.kf-acc:last-child{border-bottom:none}
.kf-acc:first-child{border-radius:12px 12px 0 0}
.kf-acc:last-child{border-radius:0 0 12px 12px}
.kf-acc:only-child{border-radius:12px}
.kf-acc:hover{background:var(--bg-accent)}
.kf-acc.cur{background:var(--bg-accent)}
.kf-avatar{flex:none;width:40px;height:40px;border-radius:50%;display:grid;place-items:center;font-size:16px;font-weight:600;background:var(--text);color:var(--card)}
.kf-acc-main{flex:1;min-width:0}
.kf-acc-main .kf-name{font-size:16px;line-height:1.4}
.kf-acc-main .kf-mail{max-width:100%;margin-top:2px;font-size:12px}
.kf-acc-meta{flex:none;width:130px;font-size:13px}
.kf-acc-meta .kf-mono{font-size:12px}
.kf-meta-label{font-size:11px;color:var(--muted);margin-bottom:2px;letter-spacing:.03em}
.kf-acc .kf-cellacts{flex:none;min-width:118px}
.kf-cellacts .kf-pill.good{background:transparent;padding:0}
.kf-empty{padding:56px 0}
@media (max-width:760px){
  .kf-acc{flex-wrap:wrap}
  .kf-acc-meta{width:auto;flex:1}
}
/* ---- 详情 ---- */
.kf-crew{display:flex;align-items:center;gap:18px;margin-top:16px}
.kf-crew-mail{font-size:16px;font-weight:600;margin-top:6px;word-break:break-all}
.kf-crew .kf-warn{margin:10px 0 0;padding:8px 12px;line-height:1.7}
a.kf-btn{text-decoration:none;display:inline-flex;align-items:center;white-space:nowrap}
@media (max-width:760px){
  .kf-crew{flex-wrap:wrap}
}
/* ---- 自动切换卡 ---- */
.kf-auto{margin-top:16px}
.kf-auto-head{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:6px}
.kf-auto .kf-warn{margin:10px 0 0;padding:8px 12px;line-height:1.7}
.kf-order-list{margin-top:8px;border:1px solid var(--border);border-radius:12px;overflow:hidden}
.kf-order-row{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:8px 12px;border-bottom:1px solid var(--border)}
.kf-order-row:last-child{border-bottom:none}
.kf-order-row.cur{background:var(--bg-accent)}
.kf-order-name{min-width:0;font-weight:500}
.kf-order-name .kf-badge{margin-left:8px;font-weight:400}
.kf-order-skip{display:inline-flex;align-items:center;gap:5px;font-size:12px;color:var(--muted);white-space:nowrap}
.kf-pick{margin-top:12px}
.kf-pick-label{display:block;font-size:11px;color:var(--muted)}
.kf-pick-option{display:inline-flex;align-items:center;gap:6px;margin:6px 16px 0 0;font-size:12px;color:var(--text);white-space:nowrap}
.kf-pick-text{font-size:12px}
.kf-order-handle{cursor:grab;color:var(--muted);font-size:13px;letter-spacing:-2px;user-select:none;flex:none}
.kf-order-row.dragging{opacity:.45}
.kf-order-row.drop-above{box-shadow:inset 0 2px 0 var(--accent)}
.kf-order-row.drop-below{box-shadow:inset 0 -2px 0 var(--accent)}
.kf-feishu{margin-top:12px;border-top:1px solid var(--border);padding-top:10px}
.kf-feishu .kf-fields{display:flex;flex-direction:column;gap:6px;margin-top:8px}
.kf-feishu .kf-input{height:30px}
/* ---- 提醒和更新 ---- */
.kf-updateline{margin-top:14px;padding-left:0}
.kf-updateline .kf-btn{color:var(--warn)}
.kf-update{margin-top:14px}
.kf-update-cmds{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11px;color:var(--text);background:var(--bg-hover);border-radius:6px;padding:10px;white-space:pre-wrap;word-break:break-all;margin:10px 0 8px;user-select:all;-webkit-user-select:all}
.kf-slots{margin-top:12px;border:1px solid var(--border);border-radius:12px;overflow:hidden}
.kf-slot{display:flex;align-items:center;gap:14px;padding:10px 14px;border-bottom:1px solid var(--border)}
.kf-slot:last-child{border-bottom:none}
.kf-slot.cur{background:var(--bg-accent)}
.kf-slot-name{flex:1;min-width:0;font-weight:600}
.kf-slot-num{font-variant-numeric:tabular-nums;text-align:right}
.kf-slot-sub{font-size:12px;font-weight:400;color:var(--muted);margin-top:2px}
.kf-slot-err{font-size:12px;color:var(--danger);margin-top:2px;max-width:360px}
.kf-slot-tag{width:64px;text-align:right}
.kf-pool-head{display:flex;align-items:flex-end;justify-content:space-between;gap:12px;flex-wrap:wrap;margin:18px 0 6px}
.kf-pool-title{font-weight:600;margin-bottom:2px}
.kf-autolog{margin-top:10px;line-height:1.8}
.kf-diag-row{display:flex;align-items:flex-start;gap:8px;padding:10px 0;border-bottom:1px solid var(--border);line-height:1.6}
.kf-diag-row:last-child{border-bottom:none}
.kf-diag-text{flex:1;min-width:0}
.kf-diag-label{font-weight:500}
.kf-diag-advice{color:var(--muted);font-size:11px;margin-top:2px}
.kf-overview{grid-template-columns:minmax(0,1.5fr) minmax(0,1fr)}
/* ---- 概览卡 ---- */
.kf-next-line{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-top:20px;font-size:16px}
.kf-next-line b{font-size:28px;font-variant-numeric:tabular-nums}
.kf-next-empty{margin-top:20px;font-size:20px;color:var(--muted)}
/* 1.11 表格版：现在 / 下一个、提醒、账号区域格和详情。 */
.kf-reminders{display:flex;flex-direction:column;gap:6px;margin-top:16px}
.kf-reminder{display:flex;align-items:center;flex-wrap:wrap;gap:4px 8px;padding:7px 10px;border-radius:7px;background:var(--bg-hover);font-size:12px;line-height:1.6}
.kf-reminder.warn{color:var(--warn)}
.kf-reminder.bad{color:var(--danger)}
.kf-reminder .kf-btn{height:24px;color:inherit}
.kf-reminder-note{color:var(--muted)}
.kf-linecard{display:flex;align-items:center;gap:10px 18px;flex-wrap:wrap;margin-top:12px;padding:12px 16px;border:1px solid var(--border);border-radius:12px;background:var(--card);font-size:12px}
.kf-crew-main{flex:1;min-width:260px}
.kf-crew-line .kf-badge,.kf-crew-line .kf-pill{margin-left:8px}
.kf-crew-line .kf-warn{margin:8px 0 0}
.kf-crew-line .kf-fine{margin-top:4px}
.kf-crew-credits{color:var(--muted);white-space:nowrap}
.kf-pool-line{display:flex;align-items:center;justify-content:flex-end;flex-wrap:wrap;gap:4px 10px;min-width:0;color:var(--muted);font-size:11px}
.kf-pool-line .kf-btn{margin-left:0;color:var(--text)}
.kf-table-section{margin-top:24px}
.kf-filters{display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin-bottom:12px}
.kf-search{width:230px;height:32px}
.kf-table-heading{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:10px;flex-wrap:nowrap}
.kf-table-heading-left{display:flex;align-items:baseline;gap:8px;min-width:0;white-space:nowrap}
.kf-table-note{margin-left:0;font-size:11px;font-weight:400;color:var(--muted)}
.kf-table{overflow:visible;border:1px solid var(--border);border-radius:12px;background:var(--card);box-shadow:var(--shadow-sm)}
.kf-table-head,.kf-account-row{display:grid;grid-template-columns:minmax(180px,1.1fr) minmax(180px,1fr) minmax(180px,1fr) 112px;box-sizing:border-box;font-size:13px;line-height:1.5}
.kf-table-head{align-items:center;min-height:36px;color:var(--muted);font-size:11px;border-bottom:1px solid var(--border)}
.kf-table-head>span{padding:0 10px}
.kf-table-head>span:first-child{padding-left:44px}
.kf-account{border-bottom:1px solid var(--border)}
.kf-account:last-child{border-bottom:none}
.kf-account-row{align-items:center;min-height:44px}
.kf-account-row.cur{background:var(--bg-accent)}
.kf-account-name{display:flex;align-items:center;gap:5px;min-width:0;padding-left:8px}
.kf-expander,.kf-name-button{border:0;background:transparent;color:var(--text);font:inherit;cursor:pointer;padding:0}
.kf-expander{display:grid;place-items:center;width:26px;height:32px;color:var(--muted);font-size:13px;line-height:1;flex:none}
.kf-name-button{font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;text-align:left}
.kf-account-name .kf-pill{height:18px;padding:0 5px;font-size:11px;flex:none}
.kf-grid-cell{display:flex;align-items:center;gap:6px;box-sizing:border-box;min-width:0;min-height:44px;padding:6px 10px;border:0;border-left:1px solid var(--border);border-radius:0;background:var(--card);color:var(--text);font:inherit;font-size:12px;line-height:1.5;text-align:left;overflow:hidden}
.cur .kf-grid-cell{background:var(--bg-accent)}
.kf-grid-cell.current{background:var(--accent-subtle);outline:2px solid var(--accent);outline-offset:-2px;z-index:1}
button.kf-grid-cell{cursor:pointer}
button.kf-grid-cell:hover:not([disabled]){background:var(--bg-hover)}
button.kf-grid-cell[disabled]{opacity:.45;cursor:not-allowed}
.kf-grid-cell.blocked{color:var(--muted);background:var(--bg-hover)}
.kf-now.level-near .kf-big{color:var(--warn)}
.kf-now.level-near .kf-bar-fill,.kf-next.level-near .kf-bar-fill{background:var(--warn)}
.kf-now.level-full .kf-big,.kf-now.level-over .kf-big{color:var(--danger)}
.kf-now.level-full .kf-bar-fill,.kf-now.level-over .kf-bar-fill,.kf-next.level-full .kf-bar-fill,.kf-next.level-over .kf-bar-fill{background:var(--danger)}
.kf-grid-cell.level-near .kf-cell-text{color:var(--warn)}
.kf-grid-cell.level-full .kf-cell-text,.kf-grid-cell.level-over .kf-cell-text{color:var(--danger)}
.kf-cell-text{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.kf-cell-left{color:var(--muted);white-space:nowrap;font-variant-numeric:tabular-nums}
.kf-cell-switch{margin-left:auto;padding:1px 7px;border:1px solid var(--border);border-radius:5px;background:var(--card);color:var(--accent);white-space:nowrap;font-weight:500;line-height:16px}
.kf-cell-current{margin-left:auto;padding:1px 7px;border-radius:10px;white-space:nowrap;background:var(--accent);color:var(--card);font-size:11px;line-height:16px}
.kf-mini-bar{display:block;width:32px;height:5px;flex:none;border-radius:3px;background:var(--bg-hover);overflow:hidden}
.kf-mini-bar>span{display:block;height:100%;border-radius:3px;background:var(--accent)}
.level-near .kf-mini-bar>span{background:var(--warn)}
.level-full .kf-mini-bar>span,.level-over .kf-mini-bar>span{background:var(--danger)}
.kf-account-actions{position:relative;display:flex;align-items:center;justify-content:flex-end;gap:2px;padding-right:6px}
.kf-account-details{padding:14px 44px 16px;border-top:1px solid var(--border);background:var(--bg-accent);font-size:12px}
.kf-detail-identity{display:flex;gap:8px 28px;flex-wrap:wrap;color:var(--muted)}
.kf-detail-identity b{color:var(--text);font-weight:500;margin-left:5px}
.kf-detail-region{padding-top:12px;margin-top:12px;border-top:1px solid var(--border);line-height:1.8}
.kf-detail-title{font-weight:600;margin-bottom:3px}
.kf-detail-title .kf-badge{margin-left:8px;font-weight:400}
.kf-detail-region .kf-fine{margin-top:2px}
.kf-detail-error{margin-top:3px;color:var(--danger)}
/* ---- 仪表盘风：环形额度、卡片强调、按钮行折叠 ---- */
.kf-now,.kf-next{border-top:3px solid var(--accent);box-shadow:var(--shadow-md)}
.kf-now.level-near,.kf-next.level-near{border-top-color:var(--warn)}
.kf-now.level-full,.kf-now.level-over,.kf-next.level-full,.kf-next.level-over{border-top-color:var(--danger)}
.kf-dash{display:flex;flex-wrap:wrap;align-items:center;gap:16px 24px;margin-top:16px}
.kf-dash-side{flex:1;min-width:0;display:flex;flex-direction:column;align-items:flex-start;gap:6px}
.kf-dash-side .kf-fine{margin-top:0}
.kf-pct{font-size:20px;font-weight:700;color:var(--accent);font-variant-numeric:tabular-nums}
.kf-ring{position:relative;flex:none;width:128px;height:128px}
.kf-ring-svg{display:block;width:100%;height:100%}
.kf-ring-track{stroke:var(--bg-hover)}
.kf-ring-fill{stroke:var(--accent)}
.kf-ring-center{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;text-align:center}
.kf-ring .kf-big{margin-top:0;line-height:1.2}
.kf-ring .kf-big small{display:block;margin-left:0;font-size:11px}
.kf-now.level-near .kf-ring-fill,.kf-next.level-near .kf-ring-fill{stroke:var(--warn)}
.kf-now.level-full .kf-ring-fill,.kf-now.level-over .kf-ring-fill,.kf-next.level-full .kf-ring-fill,.kf-next.level-over .kf-ring-fill{stroke:var(--danger)}
.kf-more{margin:0 0 16px;padding:10px 12px;border:1px solid var(--border);border-radius:12px;background:var(--card);box-shadow:var(--shadow-sm)}
@media (max-width:759px){
  .kf-dash{flex-direction:column;align-items:flex-start}
  .kf-overview{grid-template-columns:minmax(0,1fr)}
  .kf-crew-main{min-width:200px}
  .kf-table-heading{flex-wrap:wrap}
  .kf-pool-line{justify-content:flex-start}
  .kf-pool-line .kf-btn{margin-left:0}
  .kf-table{border:0;background:transparent;box-shadow:none}
  .kf-table-head{display:none}
  .kf-account{margin:10px 0;border:1px solid var(--border);border-radius:12px;background:var(--card)}
  .kf-account:last-child{border-bottom:1px solid var(--border)}
  .kf-account-row{grid-template-columns:minmax(0,1fr) auto;gap:8px;min-height:0;padding:12px}
  .kf-account-name{grid-column:1;grid-row:1;flex-wrap:wrap}
  .kf-account-actions{grid-column:2;grid-row:1}
  .kf-grid-cell{grid-column:1/-1;border:1px solid var(--border);border-radius:8px;min-height:44px}
  .kf-grid-us{grid-row:2}
  .kf-grid-eu{grid-row:3}
  .kf-account-details{margin:0 12px 12px;padding:12px 14px;border-radius:8px}
  .kf-detail-identity{flex-direction:column;gap:4px}
  .kf-search{width:100%}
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

function Btn(props) {
  const { solid, quiet, children, ...rest } = props;
  const cls = "kf-btn" + (solid ? " solid" : "") + (quiet ? " quiet" : "");
  return h("button", Object.assign({ className: cls, type: "button" }, rest), children);
}

function Modal(props) {
  return h("div", { className: "kf-mask", onMouseDown: (e) => { if (e.target === e.currentTarget) props.onClose(); } },
    h("div", { className: "kf-modal" }, props.children));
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
  Btn, Modal, Field, fmtN, fmtSeen,
};

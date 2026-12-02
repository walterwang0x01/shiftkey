// 页面文案：t(key, params) 按当前语言出中文或英文。
// 键的两份分别在 i18n-zh.mjs（原文，与 1.1.0 一字不差）和 i18n-en.mjs。
// 语言：设置里 language 是 auto 时看 document.documentElement.lang（Kiro Crew 的
// 界面语言，比如 zh-CN），以 zh 开头用中文，别的用英文，读不到用中文。

import { ZH } from "./i18n-zh.mjs";
import { EN } from "./i18n-en.mjs";

function browserLang() {
  try {
    const lang = (typeof document !== "undefined"
      && document.documentElement && document.documentElement.lang) || "";
    if (!lang) return "zh";      // 读不到就用中文
    return String(lang).toLowerCase().startsWith("zh") ? "zh" : "en";
  } catch (e) {
    return "zh";
  }
}

let override = "";        // 「跟随 Kiro Crew」算出来的语言；空 = 跟着浏览器

// chooseLang 由 page.mjs 传入 settings.language，决定整页用哪种语言。
// 只看设置里的 language 和 Kiro Crew 网页的 lang，不看后台存的 ui_lang；
// 算出来的语言和后台存的不一样时，由 page.mjs POST /api/settings 告诉后台。
export function applyLanguage(language) {
  if (language === "zh") override = "zh";
  else if (language === "en") override = "en";
  else override = "";
  return override || browserLang();
}

export function currentLang() {
  return override || browserLang();
}

export function t(key, params) {
  let text = ZH[key];
  if (text === undefined) text = key;
  if (currentLang() === "en") {
    const en = EN[key];
    if (en !== undefined) text = en;
  }
  if (params) {
    text = text.replace(/\{(\w+)\}/g, (m, name) =>
      params[name] !== undefined && params[name] !== null ? String(params[name]) : m);
  }
  return text;
}

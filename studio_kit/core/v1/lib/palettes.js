// 全片配色（规则见 00 文档第三章）。一期只选一套，改下面这一行。
const THEME = "B";
const PALETTES = {
  // base 这套默认用深底还是浅底（base: "light" 的整片浅底要先问用户）
  // dark 深底 / light 浅底 / card 深底上的卡片 / text 深底上的字 / ink 浅底上的字 / muted 没讲到的内容
  // accent 辅色（标签、箭头、普通卡片）/ accentLight 浅底上的辅色 / onAccent 辅色块上的字 / alert 风险警示
  // pop 对抗色：只有这一镜有要突出的内容才用，没有就不用 / popLight 浅底上的对抗色 / onPop 对抗色块上的字
  // A–C 用户 2026-12-26 定；D–J 从参考片里量色后整理，还没在成片里试过
  A: { name: "暖调杂志", base: "dark", dark: "#171614", light: "#F5F2EC", card: "#22201D", text: "#F3F1ED", ink: "#1C1B18", muted: "#8C877F", accent: "#C8823B", accentLight: "#C8823B", onAccent: "#171614", alert: "#B83B32", pop: "#4FB3E8", popLight: "#1F7FB8", onPop: "#171614" },
  B: { name: "冷调科技", base: "dark", dark: "#11161D", light: "#F2F5F8", card: "#1A222D", text: "#ECF1F6", ink: "#151B23", muted: "#7C8A99", accent: "#3B82C4", accentLight: "#3B82C4", onAccent: "#FFFFFF", alert: "#C94040", pop: "#FFB000", popLight: "#E07A00", onPop: "#11161D" },
  C: { name: "黑白极简", base: "dark", dark: "#121212", light: "#F5F5F5", card: "#1E1E1E", text: "#F0F0F0", ink: "#141414", muted: "#858585", accent: "#D4D4D4", accentLight: "#2B2B2B", onAccent: "#141414", alert: "#C23535", pop: "#FFD400", popLight: "#C98F00", onPop: "#121212" },
  D: { name: "米纸朱红", base: "light", dark: "#1D1A18", light: "#F1ECE3", card: "#2A2623", text: "#F4EFE7", ink: "#1D1A18", muted: "#8B857B", accent: "#6F8FAE", accentLight: "#46627F", onAccent: "#14110F", alert: "#A66A00", pop: "#EE5A3A", popLight: "#D23A20", onPop: "#14110F" },
  E: { name: "冰蓝明黄", base: "light", dark: "#0E1A26", light: "#E7EDF1", card: "#172838", text: "#EAF2F8", ink: "#0F1B27", muted: "#76838F", accent: "#2E9BEA", accentLight: "#0B78C9", onAccent: "#0E1A26", alert: "#C73A3A", pop: "#FFC21A", popLight: "#C25E00", onPop: "#0E1A26" },
  F: { name: "粉紫正红", base: "light", dark: "#1F1726", light: "#F3E9F4", card: "#2D2236", text: "#F6EEF8", ink: "#231A2B", muted: "#8A7E92", accent: "#A98BE0", accentLight: "#7655B8", onAccent: "#1F1726", alert: "#A66A00", pop: "#FF5A52", popLight: "#D4281F", onPop: "#1F1726" },
  G: { name: "深紫霓虹", base: "dark", dark: "#140F2A", light: "#EFECFA", card: "#211A40", text: "#F0EDFB", ink: "#1A1436", muted: "#8C84AD", accent: "#8468F5", accentLight: "#5E3FD6", onAccent: "#FFFFFF", alert: "#E0524F", pop: "#2FE0C8", popLight: "#00806F", onPop: "#140F2A" },
  H: { name: "墨绿暖金", base: "dark", dark: "#0F211B", light: "#EFF0E4", card: "#193128", text: "#EFF3EA", ink: "#13251E", muted: "#7F9489", accent: "#45A074", accentLight: "#2C7A54", onAccent: "#0F211B", alert: "#D1503F", pop: "#F3BC4B", popLight: "#A56400", onPop: "#0F211B" },
  I: { name: "炭黑亮绿", base: "dark", dark: "#101311", light: "#F1F4F0", card: "#1C211D", text: "#EDF2ED", ink: "#141815", muted: "#808A82", accent: "#93A398", accentLight: "#55655A", onAccent: "#101311", alert: "#D14A3E", pop: "#9BE22D", popLight: "#4B7F00", onPop: "#101311" },
  J: { name: "黑金赤红", base: "dark", dark: "#120E0D", light: "#F5EFE8", card: "#211A18", text: "#F5EEE8", ink: "#1A1413", muted: "#8F827C", accent: "#C9A25B", accentLight: "#8A6522", onAccent: "#120E0D", alert: "#E08A1E", pop: "#F0443A", popLight: "#C9281F", onPop: "#120E0D" },
};
let PAL = PALETTES[THEME];
const setTheme = (k) => (PAL = PALETTES[k]);   // 只给动效库预览切换用，成片里不要调用
// 带透明度的颜色：palA(PAL.accent, 0.4)
const palA = (hex, a) => `rgba(${[1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)).join(",")},${a})`;
// 压在某个色块上的字用深还是浅：取对比度高的那个
const onCol = (hex) => { if (hex === PAL.accent) return PAL.onAccent; if (hex === PAL.pop) return PAL.onPop; const L = (h) => [1, 3, 5].reduce((s, i, n) => { const v = parseInt(h.slice(i, i + 2), 16) / 255; return s + [0.2126, 0.7152, 0.0722][n] * (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4); }, 0.05); return (L("#FFFFFF") / L(hex)) >= L(hex) / L(PAL.dark) ? "#FFFFFF" : PAL.dark; };
// 当前底色下该用的一组颜色：PG().bg 底 / fg 字 / card 卡片 / ac 辅色 / pop 对抗色 / mu 没讲到的
const PG = (light = PAL.base === "light") => light ? { bg: PAL.light, fg: PAL.ink, card: "#FFFFFF", ac: PAL.accentLight, pop: PAL.popLight, mu: PAL.muted, light } : { bg: PAL.dark, fg: PAL.text, card: PAL.card, ac: PAL.accent, pop: PAL.pop, mu: PAL.muted, light };

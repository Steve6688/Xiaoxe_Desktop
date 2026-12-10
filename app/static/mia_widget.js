// Variables used by Scriptable.
// icon-color: purple; icon-glyph: briefcase;
// Mia的业务工作台 — iPhone 桌面小组件 (支持 小号 / 中号 / 大号 & 深浅色自适应)

const API_URL = "https://sales-workbench-kosn.onrender.com/api/widget";
const APP_URL = "https://sales-workbench-kosn.onrender.com/";

async function fetchData() {
  const fm = FileManager.local();
  const cachePath = fm.joinPath(fm.cacheDirectory(), "mia_workbench_widget.json");
  try {
    const req = new Request(API_URL);
    req.timeoutInterval = 12;
    const data = await req.loadJSON();
    fm.writeString(cachePath, JSON.stringify(data));
    return data;
  } catch (e) {
    if (fm.fileExists(cachePath)) {
      return JSON.parse(fm.readString(cachePath));
    }
    return {
      title: "Mia的业务工作台",
      counts: { urgent: "-", approvals: "-", payments: "-", customers_a: "-", after_sales: "-" },
      top_todos: ["暂时无法连接，点击打开工作台"],
      top_approvals: [],
      top_payments: [],
    };
  }
}

function makeWidget(data) {
  const family = config.widgetFamily || "medium";
  const w = new ListWidget();
  w.url = APP_URL;
  w.setPadding(14, 15, 14, 15);

  const bgTop = Color.dynamic(new Color("#f8faff"), new Color("#0f172a"));
  const bgBot = Color.dynamic(new Color("#eef2ff"), new Color("#1e1b4b"));
  const grad = new LinearGradient();
  grad.colors = [bgTop, bgBot];
  grad.locations = [0, 1];
  w.backgroundGradient = grad;

  const textPrimary = Color.dynamic(new Color("#0f172a"), new Color("#f8fafc"));
  const textSub = Color.dynamic(new Color("#64748b"), new Color("#94a3b8"));
  const cardBg = Color.dynamic(new Color("#ffffff", 0.86), new Color("#1e293b", 0.78));

  // Header
  const header = w.addStack();
  header.centerAlignContent();
  const titleTxt = header.addText("✨ " + (data.title || "Mia的业务工作台"));
  titleTxt.font = Font.boldSystemFont(family === "small" ? 13 : 14);
  titleTxt.textColor = textPrimary;
  titleTxt.lineLimit = 1;
  header.addSpacer();
  const now = new Date();
  const hh = String(now.getHours()).padStart(2, "0");
  const mm = String(now.getMinutes()).padStart(2, "0");
  const timeTxt = header.addText(`${hh}:${mm}`);
  timeTxt.font = Font.mediumMonospacedSystemFont(11);
  timeTxt.textColor = textSub;

  w.addSpacer(10);

  const c = data.counts || {};
  function addStatTile(parent, label, val, colorHex) {
    const box = parent.addStack();
    box.layoutVertically();
    box.backgroundColor = cardBg;
    box.cornerRadius = 11;
    box.setPadding(7, 9, 7, 9);
    const v = box.addText(String(val ?? 0));
    v.font = Font.boldRoundedSystemFont(family === "small" ? 18 : 20);
    v.textColor = new Color(colorHex);
    const l = box.addText(label);
    l.font = Font.mediumSystemFont(10);
    l.textColor = textSub;
    l.lineLimit = 1;
    return box;
  }

  if (family === "small") {
    const r1 = w.addStack();
    r1.spacing = 7;
    addStatTile(r1, "待办", c.urgent, "#f43f5e");
    addStatTile(r1, "待审批", c.approvals, "#f59e0b");
    w.addSpacer(7);
    const r2 = w.addStack();
    r2.spacing = 7;
    addStatTile(r2, "待回款", c.payments, "#6366f1");
    addStatTile(r2, "A类客", c.customers_a, "#10b981");
  } else {
    // Medium & Large: 4-column KPI bar
    const row = w.addStack();
    row.spacing = 8;
    addStatTile(row, "紧急待办", c.urgent, "#f43f5e");
    addStatTile(row, "飞书审批", c.approvals, "#f59e0b");
    addStatTile(row, "待回款", c.payments, "#6366f1");
    addStatTile(row, "A类客户", c.customers_a, "#10b981");

    w.addSpacer(9);

    // Live highlights
    const lines = [];
    for (const t of (data.top_todos || []).slice(0, family === "large" ? 3 : 1)) {
      lines.push({ tag: "待办", color: "#f43f5e", text: t });
    }
    for (const a of (data.top_approvals || []).slice(0, family === "large" ? 2 : 1)) {
      lines.push({ tag: "审批", color: "#f59e0b", text: a.title });
    }
    for (const p of (data.top_payments || []).slice(0, family === "large" ? 2 : 1)) {
      lines.push({ tag: "回款", color: "#6366f1", text: `${p.customer_name} ${p.amount || ""}`.trim() });
    }

    const maxLines = family === "large" ? 6 : 2;
    if (lines.length === 0) {
      const empty = w.addText("今日事项已清空，状态很棒 🎉");
      empty.font = Font.mediumSystemFont(12);
      empty.textColor = textSub;
    } else {
      for (const item of lines.slice(0, maxLines)) {
        const line = w.addStack();
        line.centerAlignContent();
        line.spacing = 6;
        const badge = line.addText(item.tag);
        badge.font = Font.boldSystemFont(10);
        badge.textColor = new Color(item.color);
        const txt = line.addText(item.text);
        txt.font = Font.mediumSystemFont(12);
        txt.textColor = textPrimary;
        txt.lineLimit = 1;
        w.addSpacer(4);
      }
    }
  }

  w.refreshAfterDate = new Date(Date.now() + 10 * 60 * 1000);
  return w;
}

const data = await fetchData();
const widget = makeWidget(data);
if (config.runsInWidget) {
  Script.setWidget(widget);
} else {
  await widget.presentMedium();
}
Script.complete();

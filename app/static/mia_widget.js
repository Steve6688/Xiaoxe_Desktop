// Variables used by Scriptable.
// icon-color: purple; icon-glyph: briefcase;
// Mia的业务工作台 — iPhone 桌面小组件 (专为大号卡片满屏待办优化，兼容小/中/大号 & 深浅色)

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
      counts: { urgent: "-", approvals: "-", payments: "-", customers_a: "-" },
      top_todos: ["暂时无法连接，点击打开工作台"],
      top_todo_items: [],
    };
  }
}

function makeWidget(data) {
  const family = config.widgetFamily || "large";
  const isLarge = family === "large";
  const w = new ListWidget();
  w.url = APP_URL;
  w.setPadding(12, 14, 12, 14);

  const bgTop = Color.dynamic(new Color("#f8faff"), new Color("#0f172a"));
  const bgBot = Color.dynamic(new Color("#eef2ff"), new Color("#1e1b4b"));
  const grad = new LinearGradient();
  grad.colors = [bgTop, bgBot];
  grad.locations = [0, 1];
  w.backgroundGradient = grad;

  const textPrimary = Color.dynamic(new Color("#0f172a"), new Color("#f8fafc"));
  const textSub = Color.dynamic(new Color("#64748b"), new Color("#94a3b8"));
  const cardBg = Color.dynamic(new Color("#ffffff", 0.86), new Color("#1e293b", 0.78));
  const rowBg = Color.dynamic(new Color("#ffffff", 0.68), new Color("#1e293b", 0.56));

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

  w.addSpacer(8);

  const c = data.counts || {};
  function addStatTile(parent, label, val, colorHex) {
    const box = parent.addStack();
    box.layoutVertically();
    box.backgroundColor = cardBg;
    box.cornerRadius = 11;
    box.setPadding(6, 8, 6, 8);
    const v = box.addText(String(val ?? 0));
    v.font = Font.boldRoundedSystemFont(family === "small" ? 18 : 19);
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
    // 顶部 4 列紧凑核心数字
    const row = w.addStack();
    row.spacing = 7;
    addStatTile(row, "紧急待办", c.urgent, "#f43f5e");
    addStatTile(row, "飞书审批", c.approvals, "#f59e0b");
    addStatTile(row, "待回款", c.payments, "#6366f1");
    addStatTile(row, "A类客户", c.customers_a, "#10b981");

    w.addSpacer(8);

    // 列表小标题
    const sec = w.addStack();
    sec.centerAlignContent();
    const secTitle = sec.addText("待办清单");
    secTitle.font = Font.boldSystemFont(11);
    secTitle.textColor = textSub;
    sec.addSpacer();
    const totalPending = c.urgent ?? 0;
    const secCount = sec.addText(`共 ${totalPending} 项`);
    secCount.font = Font.mediumSystemFont(10);
    secCount.textColor = textSub;

    w.addSpacer(5);

    // 数字下方仅显示待办清单（大号最多显示 10 条，中号最多 3 条）
    const maxLines = isLarge ? 10 : 3;
    const rawItems = (data.top_todo_items && data.top_todo_items.length)
      ? data.top_todo_items
      : (data.top_todos || []).map(t => ({ title: t, priority: "high" }));
    const todos = rawItems.slice(0, maxLines);

    if (todos.length === 0) {
      const empty = w.addText("今日待办已全部清空 🎉");
      empty.font = Font.mediumSystemFont(12);
      empty.textColor = textSub;
    } else {
      const pColor = { high: "#f43f5e", medium: "#f59e0b", low: "#6366f1" };
      for (let i = 0; i < todos.length; i++) {
        const item = todos[i];
        const line = w.addStack();
        line.centerAlignContent();
        line.spacing = 6;
        if (isLarge) {
          line.backgroundColor = rowBg;
          line.cornerRadius = 8;
          line.setPadding(4, 8, 4, 8);
        }
        const dot = line.addText("●");
        dot.font = Font.systemFont(8);
        dot.textColor = new Color(pColor[item.priority] || "#f43f5e");

        const txt = line.addText(item.title || "");
        txt.font = Font.mediumSystemFont(isLarge ? 12 : 11.5);
        txt.textColor = textPrimary;
        txt.lineLimit = 1;
        line.addSpacer();

        if (i < todos.length - 1) {
          w.addSpacer(isLarge ? 4 : 3);
        }
      }
    }
  }

  // 底部弹性占位，确保所有内容从顶部紧密排列，不再上下留大片空白
  w.addSpacer();
  w.refreshAfterDate = new Date(Date.now() + 10 * 60 * 1000);
  return w;
}

const data = await fetchData();
const widget = makeWidget(data);
if (config.runsInWidget) {
  Script.setWidget(widget);
} else {
  await widget.presentLarge();
}
Script.complete();

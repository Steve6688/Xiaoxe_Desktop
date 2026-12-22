// Variables used by Scriptable.
// icon-color: purple; icon-glyph: briefcase;
// Mia的业务工作台 — iPhone 桌面小组件 (按三个优先级分类 + 点击勾选完成)

const API_URL = "https://xiaoxedesktop-production.up.railway.app/api/widget";
const APP_URL = "https://xiaoxedesktop-production.up.railway.app/";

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
      top_todos: [],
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

    const rawItems = (data.top_todo_items && data.top_todo_items.length)
      ? data.top_todo_items
      : (data.top_todos || []).map((t, idx) => ({ id: null, title: t, priority: "high" }));

    if (rawItems.length === 0) {
      const empty = w.addText("今日待办已全部清空 🎉");
      empty.font = Font.mediumSystemFont(12);
      empty.textColor = textSub;
    } else {
      const groups = [
        { key: "high", label: "紧急", color: "#f43f5e" },
        { key: "medium", label: "重要", color: "#f59e0b" },
        { key: "low", label: "普通", color: "#6366f1" },
      ];
      let remaining = isLarge ? 9 : 3;

      for (const g of groups) {
        if (remaining <= 0) break;
        const list = rawItems.filter(x => (x.priority || "high") === g.key);
        if (list.length === 0) continue;

        // 优先级分组标题
        const gh = w.addStack();
        gh.centerAlignContent();
        gh.spacing = 4;
        const gDot = gh.addText("●");
        gDot.font = Font.systemFont(8);
        gDot.textColor = new Color(g.color);
        const gTitle = gh.addText(`${g.label} (${list.length})`);
        gTitle.font = Font.boldSystemFont(10.5);
        gTitle.textColor = new Color(g.color);
        gh.addSpacer();
        w.addSpacer(3);

        for (const item of list) {
          if (remaining <= 0) break;
          const line = w.addStack();
          line.centerAlignContent();
          line.spacing = 6;
          if (item.id) {
            line.url = `${APP_URL}api/widget/complete/${item.id}`;
          }
          if (isLarge) {
            line.backgroundColor = rowBg;
            line.cornerRadius = 8;
            line.setPadding(4, 8, 4, 8);
          }

          // 勾选框图标
          const sym = SFSymbol.named("square");
          sym.applyFont(Font.mediumSystemFont(12));
          const chk = line.addImage(sym.image);
          chk.imageSize = new Size(13, 13);
          chk.tintColor = new Color(g.color);

          const txt = line.addText(item.title || "");
          txt.font = Font.mediumSystemFont(isLarge ? 12 : 11.5);
          txt.textColor = textPrimary;
          txt.lineLimit = 1;
          line.addSpacer();

          w.addSpacer(3);
          remaining--;
        }
        w.addSpacer(3);
      }
    }
  }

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

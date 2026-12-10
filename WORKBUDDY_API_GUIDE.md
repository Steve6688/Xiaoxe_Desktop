# 销售个人工作台 — WorkBuddy & Mac/iPhone 联调接口文档

> 本工作台为 iPhone / Mac 通用 PWA 应用，内置 SQLite 数据持久化与标准 REST Webhook，可直接配合 **WorkBuddy 飞书连接器** 或 **开源飞书 MCP** 使用。

---

## 一、快速启动（发给对方在 Mac 上直接运行）

1. 将整个 `sales_workbench` 文件夹发给对方。
2. 在 Mac 终端进入该目录并运行：
   ```bash
   chmod +x start.sh && ./start.sh
   ```
3. 启动后会输出：
   - **Mac 浏览器访问**：`http://127.0.0.1:8899`
   - **iPhone Safari 访问**：`http://<Mac的局域网IP>:8899`（点击底部分享 →「添加到主屏幕」即可像原生 App 一样使用）
   - **交互式 API 文档（Swagger）**：`http://127.0.0.1:8899/docs`
   - **默认登录 PIN**：`8888`（可通过环境变量 `WORKBENCH_PIN` 修改）
   - **WorkBuddy 鉴权密钥**：`wb_sales_2026_secret`（可通过环境变量 `WORKBENCH_API_KEY` 修改）

> 如需外网访问（例如 iPhone 用 5G 流量或云端 WorkBuddy 推送），可使用 `cloudflared tunnel --url http://127.0.0.1:8899` 一键生成 HTTPS 公网地址，或部署到任意云服务器。

---

## 二、WorkBuddy 定时推送接口（核心）

所有接口均支持以下任意一种鉴权 Header：
- `X-API-Key: wb_sales_2026_secret`
- `Authorization: Bearer wb_sales_2026_secret`

### 1. 推送「硬件采购 V3 待处理审批」（建议 WorkBuddy 每日 10:00 触发）

- **URL**：`POST http://<你的地址>:8899/api/webhooks/feishu/approvals`
- **请求体（JSON）**：
```json
{
  "replace_pending": true,
  "items": [
    {
      "external_id": "FEISHU_INSTANCE_CODE_001",
      "title": "硬件采购V3 - 星辰公寓 40把智能门锁",
      "approval_type": "硬件采购V3",
      "applicant": "销售张三",
      "apartment_name": "星辰公寓",
      "amount": "¥19,200",
      "status": "pending",
      "submitted_at": "2026-12-08 09:30",
      "feishu_url": "https://applink.feishu.cn/...",
      "detail": "当前审批节点：财务总监审批中"
    }
  ]
}
```
- 说明：`replace_pending: true` 表示以本次推送的列表为准，之前库里已不在审批中的旧单据会自动标记为已完成。

### 2. 推送「待回款客户任务」（每日更新，自动按客户名称聚合）

- **URL**：`POST http://<你的地址>:8899/api/webhooks/feishu/payment-tasks`
- **请求体（JSON）**：
```json
{
  "replace_pending": true,
  "items": [
    {
      "external_id": "FEISHU_TASK_GUID_001",
      "customer_name": "悦居白领公寓",
      "task_title": "催收 12 月 SaaS 年费尾款",
      "amount": "¥18,000",
      "due_date": "2026-12-10",
      "assignee": "我",
      "status": "pending",
      "feishu_url": "https://applink.feishu.cn/...",
      "note": "已开票，财务确认本周打款"
    }
  ]
}
```
- 说明：前端会自动按 `customer_name`（客户名称）分组聚合展示。

---

## 三、其他模块完整 REST API（供 WorkBuddy 对话式读写）

| 模块 | 方法与路径 | 说明 |
| --- | --- | --- |
| 总览数据 | `GET /api/dashboard` | 一次拉取 7 大模块完整数据与统计 |
| 每日紧急待办 | `GET/POST /api/todos`、`PATCH/DELETE /api/todos/{id}` | 增删改查、勾选完成 |
| 重点客户售后 | `GET/POST /api/after-sales`、`PATCH/DELETE /api/after-sales/{id}` | 公寓名、负责人、电话、问题、状态流转 |
| A/B 类客户 | `GET/POST /api/customers`、`POST /api/customers/{id}/close`、`POST /api/customers/{id}/upgrade` | A类勾选成交归档、B类一键升A类 |
| 待办速记 | `GET/POST /api/tomorrow-notes`、`POST /api/tomorrow-notes/{id}/promote` | 快速记录待办、一键转入待办 |

---

## 四、直接发给 WorkBuddy 的定时任务指令模板

> **每日 10:00 硬件采购审批同步：**
> 「请通过飞书连接器查询我近 7 天发起的、目前仍在审批中的『硬件采购V3』审批单，整理为 JSON 后调用 `POST http://<地址>:8899/api/webhooks/feishu/approvals`（Header 带 `X-API-Key: wb_sales_2026_secret`，`replace_pending: true`）推送到我的销售工作台。」

> **每日待回款任务同步：**
> 「请通过飞书连接器查询飞书任务中公司分配给我的『待回款』相关未完成任务，提取客户名称、任务标题、金额和截止日期，调用 `POST http://<地址>:8899/api/webhooks/feishu/payment-tasks`（Header 带 `X-API-Key: wb_sales_2026_secret`，`replace_pending: true`）推送到我的销售工作台。」

---

## 五、开源飞书 MCP 参考（备选方案）

如果除了 WorkBuddy 飞书连接器外，还需要开源的飞书 MCP，推荐使用飞书官方开源的 **Lark OpenAPI MCP**：
- 包名：`@larksuiteoapi/lark-mcp`（GitHub: `larksuite/lark-openapi-mcp`）
- 特点：官方维护，原生支持飞书「审批（Approval）」「任务（Task v2）」「多维表格」「消息」等全量 OpenAPI，可直接配置在支持 MCP 的客户端或 WorkBuddy 中调用，再把查询结果 POST 到本工作台接口。

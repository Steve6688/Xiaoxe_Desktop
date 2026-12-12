"""Run with .venv Python via unittest discover -s tests."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import db, main


class DashboardTests(TestCase):
    def setUp(self):
        tmp = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.multiple(db, IS_PG=False, DB_PATH=Path(tmp) / "workbench.db"))
        self.client = self.enterContext(TestClient(main.app))

    def test_conditional_refresh_and_day_change(self):
        first = self.client.get("/api/dashboard")
        tag = {"If-None-Match": first.headers["etag"]}
        unchanged = self.client.get("/api/dashboard", headers=tag)
        self.assertEqual(unchanged.status_code, 304)
        self.assertEqual(unchanged.content, b"")
        self.assertEqual(unchanged.headers["x-workbench-shell"], self.client.get("/api/health").json()["shell"])
        self.assertIn(main.SHELL_ID, self.client.get("/").text)
        self.assertIn(main.SHELL_ID, self.client.get("/sw.js").text)
        with patch.object(main, "today_str", return_value="2099-01-01"):
            changed = self.client.get("/api/dashboard", headers=tag)
            self.assertEqual(changed.status_code, 200)
            self.assertNotEqual(changed.headers["etag"], first.headers["etag"])

    def test_one_connection_and_matching_reports(self):
        month = main.today_str()[:7]
        main.create_customer(main.CustomerCreate(expected_amount=123, expected_deal_date=month))
        with db.db_cursor() as cur:
            for status in ("paid", "pending"):
                cur.execute(
                    "INSERT INTO payment_tasks(customer_name, task_title, amount, expected_pay_date, status, synced_at) "
                    "VALUES ('customer','task','456', ?, ?, ?)", (month, status, main.now_iso())
                )
        with patch.object(db.sqlite3, "connect", wraps=db.sqlite3.connect) as connect:
            data = self.client.get("/api/dashboard").json()
            self.assertEqual(connect.call_count, 1)
        for key, amount in (("deal", 123), ("payment", 456)):
            report = self.client.get(f"/api/reports/{key}s").json()
            self.assertEqual(report["current_month_amount"], amount)
            for field, value in data["report_summary"][key].items():
                self.assertEqual(value, report[field])

    def test_concurrent_follow_up(self):
        with db.db_cursor() as cur:
            cur.execute(
                "INSERT INTO follow_up_tasks(customer_id, content, target_date, created_at) "
                "VALUES (1, 'call', ?, ?)", (main.today_str(), main.now_iso())
            )
        with ThreadPoolExecutor(max_workers=4) as pool:
            counts = list(pool.map(lambda _: main.sync_due_follow_ups(), range(8)))
        self.assertEqual(sum(counts), 1)
        self.assertEqual(len(main.list_todos()), 1)

    def test_merge_notes_once(self):
        with db.db_cursor() as cur:
            for title, done, promoted in (("new", 0, 0), ("done", 1, 0), ("old", 1, 1)):
                cur.execute(
                    "INSERT INTO tomorrow_notes (content,target_date,priority,note,is_promoted,is_done,created_at) "
                    "VALUES (?, '2030-05-10', 'medium', 'context', ?, ?, '2026-12-01')",
                    (title, promoted, done),
                )
        main.on_startup()
        main.on_startup()
        data = self.client.get("/api/dashboard").json()
        self.assertEqual(data["summary"]["urgent_pending"], 1)
        self.assertEqual([(t["title"], t["is_done"]) for t in data["todos"]], [("new", 0), ("done", 1)])
        todo = data["todos"][0]
        self.assertEqual((todo["due_date"], todo["priority"], todo["note"]), ("2030-05-10", "medium", "context"))
        self.assertEqual(self.client.get("/api/widget").json()["counts"]["urgent"], 1)

    def test_legacy_note_api_shares_one_task(self):
        path = "/api/tomorrow-notes"
        note = self.client.post(path, json={"content":"task"}).json()
        record = f"{path}/{note['id']}"
        for _ in range(2):
            self.assertEqual(self.client.post(record+"/promote").json()["todo"]["id"], note["todo_id"])
        self.client.patch(record, json={"content":"updated"})
        self.assertEqual([t["title"] for t in main.list_todos()], ["updated"])
        self.client.patch(f"/api/todos/{note['todo_id']}", json={"is_done":True})
        self.assertEqual(self.client.get(path).json()[0]["is_done"], 1)
        self.client.delete(record)
        self.assertEqual(main.list_todos(), [])

"""知识库的本地索引回归测试。"""
import os
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch


NOW = datetime(2026, 11, 25, 14, 5)


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="qn_knowledge_")
        self.addCleanup(directory.cleanup)
        profile = str(Path(directory.name) / "profile")
        with patch.dict(os.environ, {"QUICKNOTE_HOME": profile}):
            import storage

        database = patch.object(storage, "DB_PATH", str(Path(directory.name) / "notes.db"))
        database.start()
        self.addCleanup(database.stop)
        self.storage = storage
        self.save_dir = str(Path(directory.name) / "markdown")
        self.storage.init_db()

    def save(self, text, source="", title="", days=0):
        at = NOW + timedelta(days=days)
        return self.storage.append_note(text, source, title, self.save_dir, dt=at)

    def test_empty_then_live_summary(self):
        empty = self.storage.knowledge_summary(NOW)
        self.assertEqual(empty, {
            "today": 0, "last_7_days": 0, "total": 0, "active_days": 0,
            "sources": [], "days": [], "topics": [],
        })

        note = self.save("废水对照组 #工艺 #工艺", "Edge")
        self.save("了解水处理 #工艺", "Edge ", days=-6)
        self.save("备忘片段", days=1)
        with closing(self.storage._conn()) as database, database:
            database.execute(
                "INSERT INTO notes(ts, text, proc, title) VALUES(?,?,?,?)",
                ("2026-11-18 07:00:00", "旧版实验摘录", "Word", "历史笔记"),
            )

        summary = self.storage.knowledge_summary(NOW)
        self.assertEqual((summary["today"], summary["last_7_days"], summary["total"],
                          summary["active_days"]), (1, 2, 4, 4))
        self.assertEqual(summary["sources"][0], {"value": "Edge", "count": 2})
        self.assertEqual([row["value"] for row in summary["days"]],
                         ["2026-11-26", "2026-11-25", "2026-11-19", "2026-11-18"])
        self.assertEqual({row["value"]: row["count"] for row in summary["topics"]},
                         {"工艺": 2, "环境与水处理": 2, "科研与实验": 2, "未分类": 1})

        self.assertTrue(self.storage.delete_note(note["id"]))
        self.assertEqual(self.storage.knowledge_summary(NOW)["total"], 3)
        self.assertEqual(self.storage.knowledge_summary(NOW)["today"], 0)

    def test_group_pagination_and_literal_search(self):
        old = self.save("数据集 100% #LAB", "Edge", days=-2)
        new = self.save("摘录 #lab", "Edge", "Python", days=-1)
        missing = self.save("生活随记")

        lookup = self.storage.knowledge_notes
        self.assertEqual([note["id"] for note in lookup("topic", "lab")], [new["id"], old["id"]])
        self.assertEqual([note["id"] for note in lookup("topic", "lab", 1, 1)], [old["id"]])
        self.assertEqual([note["id"] for note in lookup("topic", "lab", keyword="100%")], [old["id"]])
        self.assertEqual([note["id"] for note in lookup("source", "Edge", keyword="python")], [new["id"]])
        self.assertEqual([note["id"] for note in lookup("source", "未知来源")], [missing["id"]])
        self.assertEqual([note["id"] for note in lookup("day", "2026-11-25")], [missing["id"]])
        self.assertEqual(lookup("day", "2026-11-17"), [])

    def test_plain_heading_and_url_are_not_tags(self):
        from knowledge import topics_for_note

        self.assertEqual(topics_for_note("# 标题", "https://example.com/#锚点"), ("未分类",))
        self.assertEqual(topics_for_note("标题", "项目 （＃主题） #主题"), ("主题",))


if __name__ == "__main__":
    unittest.main()

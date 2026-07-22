from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from taobao_scraper.storage import TaobaoStore


class StorageTests(unittest.TestCase):
    def test_dedup_resume_reply_binding_and_jsonl(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = TaobaoStore(root / "test.sqlite3")
            run_id = store.start_run("test")
            comment = {
                "id": "main-1",
                "userInfo": {
                    "nickName": "tester",
                    "credit": "https://img.alicdn.com/x/O1CN019QZnaG1U1LtUAPn6e_!!badge.png",
                },
                "skuText": {"颜色": "黑色"},
                "reviewInfo": {"date": "today", "content": "good"},
                "interactInfo": {"commentCount": 2, "likeCount": 1},
            }
            replies = [
                {
                    "commentId": "reply-1",
                    "targetId": "main-1",
                    "parentId": "0",
                    "commenterNick": "a",
                    "content": "q",
                    "features": {
                        "userCreditLevel": "10",
                        "userCreditScore": "501",
                    },
                    "replyList": [
                        {
                            "commentId": "reply-2",
                            "targetId": "main-1",
                            "parentId": "reply-1",
                            "commenterNick": "tester",
                            "content": "a",
                        }
                    ],
                }
            ]
            first = store.ingest(
                run_id=run_id,
                item_id="item-1",
                page_url="https://detail.tmall.com/item.htm?id=item-1",
                title="item",
                comments=[comment],
                reply_panels=[{"target_id": "main-1", "declared_count": 2, "list": replies}],
                responses=[],
            )
            second = store.ingest(
                run_id=run_id,
                item_id="item-1",
                page_url="https://detail.tmall.com/item.htm?id=item-1",
                title="item",
                comments=[comment],
                reply_panels=[{"target_id": "main-1", "declared_count": 2, "list": replies}],
                responses=[],
            )
            self.assertEqual(len(first.new_comments), 1)
            self.assertEqual(first.replies_added, 2)
            self.assertEqual(second.replies_added, 0)
            self.assertEqual(store.stats("item-1")["comments"], 1)
            self.assertEqual(store.stats("item-1")["replies"], 2)
            self.assertEqual(store.stats("item-1")["pending"], 0)
            output = root / "result.jsonl"
            self.assertEqual(store.export_jsonl(output), 1)
            record = json.loads(output.read_text(encoding="utf-8").strip())
            self.assertEqual(record["reply_collection"]["integrity"], "complete")
            self.assertEqual(len(record["replies"]), 1)
            self.assertEqual(len(record["replies"][0]["children"]), 1)
            self.assertEqual(record["user_credit"]["level"], 10)
            self.assertEqual(record["user_credit"]["label"], "钻石5")
            self.assertEqual(record["user_credit"]["source"], "badge_visual_verified")
            self.assertEqual(record["replies"][0]["user_credit_level"], 10)
            self.assertEqual(record["replies"][0]["user_credit_score"], 501)
            store.finish_run(run_id, "complete")
            store.close()


if __name__ == "__main__":
    unittest.main()

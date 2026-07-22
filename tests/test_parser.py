from __future__ import annotations

import unittest

from taobao_scraper.parser import (
    VERIFIED_MAIN_CREDIT_BADGES,
    credit_level_label,
    flatten_reply_roots,
    normalize_comment,
)


class ParserTests(unittest.TestCase):
    def test_verified_credit_badge_levels(self) -> None:
        self.assertEqual(
            VERIFIED_MAIN_CREDIT_BADGES["O1CN019QZnaG1U1LtUAPn6e"],
            (10, "钻石5"),
        )
        self.assertEqual(credit_level_label(13), "皇冠3")

    def test_comment_and_append_are_normalized(self) -> None:
        raw = {
            "id": "1309679956459",
            "userInfo": {
                "nickName": "5**r",
                "credit": "https://img.alicdn.com/x/O1CN019QZnaG1U1LtUAPn6e_!!badge.png",
                "vip88Pic": "vip.png",
            },
            "skuText": {"机身颜色": "黑色", "存储容量": "128GB"},
            "reviewInfo": {
                "date": "2026年7月10日",
                "content": "手机很流畅",
                "picList": [{"url": "image"}],
                "videoList": [],
            },
            "interactInfo": {"commentCount": "6", "likeCount": "7"},
            "reviewAppendInfo": {"intervalDay": 4, "content": "手感很好"},
        }
        value = normalize_comment(raw)
        self.assertEqual(value["comment_id"], "1309679956459")
        self.assertEqual(value["nickname"], "5**r")
        self.assertEqual(value["declared_reply_count"], 6)
        self.assertEqual(value["like_count"], 7)
        self.assertEqual(value["append_review"]["interval_days"], 4)
        self.assertIsNone(value["rating"])
        self.assertEqual(value["credit_badge_id"], "O1CN019QZnaG1U1LtUAPn6e")
        self.assertEqual(value["vip88_badge_url"], "vip.png")

    def test_nested_reply_tree_flattens_to_six_unique_replies(self) -> None:
        roots = []
        for index in range(3):
            parent = str(573678802024 + index)
            child = str(574168008492 + index)
            roots.append(
                {
                    "commentId": parent,
                    "targetId": "1309679956459",
                    "parentId": "0",
                    "commenterNick": f"user-{index}",
                    "content": "question",
                    "replyList": [
                        {
                            "commentId": child,
                            "targetId": "1309679956459",
                            "parentId": parent,
                            "commenterNick": "5Sgr",
                            "content": "answer",
                            "features": {
                                "userCreditLevel": "7",
                                "userCreditScore": "180",
                                "userCreditPic": "https://img.alicdn.com/x/O1CN01QEAUOB1emCp1VfxOm_!!badge.png",
                                "purchased": "1",
                                "isAuthor": "作者",
                            },
                        }
                    ],
                }
            )
        flattened = flatten_reply_roots(roots)
        self.assertEqual(len(flattened), 6)
        children = [item for item in flattened if item["depth"] == 1]
        self.assertEqual(len(children), 3)
        self.assertTrue(all(item["parent_reply_id"] for item in children))
        self.assertTrue(all(item["target_comment_id"] == "1309679956459" for item in flattened))
        self.assertTrue(all(item["user_credit_level"] == 7 for item in children))
        self.assertTrue(all(item["is_author"] for item in children))


if __name__ == "__main__":
    unittest.main()

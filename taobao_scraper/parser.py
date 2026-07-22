from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from typing import Any


# These badge assets were opened and visually checked on 2026-07-21. Taobao's
# numeric credit scale is continuous: hearts 1-5, diamonds 6-10 and crowns
# 11-15. Unknown/new assets are deliberately not guessed.
VERIFIED_MAIN_CREDIT_BADGES: dict[str, tuple[int, str]] = {
    "O1CN01NWIAh91b4k8Wrq3fW": (1, "红心1"),
    "O1CN01xQOiRf1HMnR1zUgvc": (2, "红心2"),
    "O1CN014ujwU11R6tqL7WeQH": (3, "红心3"),
    "O1CN01CNstjx25mCBct4Rc6": (4, "红心4"),
    "O1CN01Qym7UU1XAv0yfDV6O": (5, "红心5"),
    "O1CN01Bm9gkz1yASEqBM8xQ": (6, "钻石1"),
    "O1CN01vy8zTE1Zeo5lC6lTQ": (7, "钻石2"),
    "O1CN01QZTjHW1F4oegDvuEX": (8, "钻石3"),
    "O1CN01ZlCYMx1nbVriw6u0S": (9, "钻石4"),
    "O1CN019QZnaG1U1LtUAPn6e": (10, "钻石5"),
    "O1CN01PIYxrZ22FGrmiDphN": (11, "皇冠1"),
    "O1CN01phm4Vd24PvJPU1Vhb": (12, "皇冠2"),
    "O1CN01bVUV1e1sKAx4tOKgr": (13, "皇冠3"),
}


def credit_level_label(level: int | None) -> str:
    if level is None or level < 1:
        return ""
    if level <= 5:
        return f"红心{level}"
    if level <= 10:
        return f"钻石{level - 5}"
    if level <= 15:
        return f"皇冠{level - 10}"
    return f"等级{level}"


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def fingerprint(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def to_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def nullable_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def credit_badge_id(url: Any) -> str:
    match = re.search(r"(O1CN[0-9A-Za-z]+)", str(url or ""))
    return match.group(1) if match else ""


def to_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().casefold() in {"1", "true", "yes", "y"}


def normalize_comment(raw: dict[str, Any]) -> dict[str, Any]:
    review = _mapping(raw.get("reviewInfo"))
    user = _mapping(raw.get("userInfo"))
    interact = _mapping(raw.get("interactInfo"))
    append = _mapping(raw.get("reviewAppendInfo"))
    badge_url = str(user.get("credit") or "")
    comment_id = str(raw.get("id") or raw.get("commentId") or "").strip()
    media = {
        "pictures": _list(review.get("picList")),
        "videos": _list(review.get("videoList")),
    }
    append_value: dict[str, Any] | None = None
    if append:
        append_value = {
            "interval_days": to_int(append.get("intervalDay")),
            "content": str(append.get("content") or ""),
            "pictures": _list(append.get("picList")),
            "videos": _list(append.get("videoList")),
            "reply": append.get("reply"),
        }
    return {
        "comment_id": comment_id,
        "nickname": str(user.get("nickName") or raw.get("displayUserNick") or ""),
        "date": str(review.get("date") or raw.get("date") or ""),
        "sku": _mapping(raw.get("skuText")),
        "content": str(review.get("content") or raw.get("content") or ""),
        "media": media,
        "append_review": append_value,
        "declared_reply_count": to_int(
            interact.get("commentCount") or raw.get("commentCount")
        ),
        "like_count": to_int(interact.get("likeCount") or raw.get("likeCount")),
        "rating": None,
        "user_info": user,
        "credit_badge_url": badge_url,
        "credit_badge_id": credit_badge_id(badge_url),
        "vip88_badge_url": str(user.get("vip88Pic") or ""),
    }


def flatten_reply_roots(roots: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[str] = set()

    def visit(raw: dict[str, Any], parent: str | None, depth: int) -> None:
        reply_id = str(raw.get("commentId") or raw.get("id") or "").strip()
        if not reply_id:
            reply_id = fingerprint({"raw": raw, "parent": parent})
        target_id = str(raw.get("targetId") or "").strip()
        stable = f"{target_id}:{reply_id}"
        if stable in seen:
            return
        seen.add(stable)
        explicit_parent = str(raw.get("parentId") or "").strip()
        parent_id = parent or (explicit_parent if explicit_parent not in {"", "0"} else None)
        features = _mapping(raw.get("features"))
        badge_url = str(features.get("userCreditPic") or "")
        result.append(
            {
                "reply_id": reply_id,
                "target_comment_id": target_id,
                "parent_reply_id": parent_id,
                "depth": depth,
                "nickname": str(raw.get("commenterNick") or raw.get("nickName") or ""),
                "user_id": str(raw.get("commenterId") or ""),
                "content": str(raw.get("content") or ""),
                "date": str(raw.get("absoluteTimeStr") or raw.get("publishTimeStr") or ""),
                "published_at": str(raw.get("publishTime") or ""),
                "address": str(raw.get("publishAddress") or ""),
                "like_count": to_int(_mapping(raw.get("interactDatas")).get("likeCount")),
                "user_credit_level": nullable_int(features.get("userCreditLevel")),
                "user_credit_score": nullable_int(features.get("userCreditScore")),
                "credit_badge_url": badge_url,
                "credit_badge_id": credit_badge_id(badge_url),
                "is_purchased": to_bool(features.get("purchased")),
                "is_author": bool(str(features.get("isAuthor") or "").strip()),
                "raw": raw,
            }
        )
        for child in _list(raw.get("replyList")):
            if isinstance(child, dict):
                visit(child, reply_id, depth + 1)

    for root in roots:
        if isinstance(root, dict):
            visit(root, None, 0)
    return result


def comments_from_payload(payload: dict[str, Any]) -> list[dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            if (
                (value.get("id") or value.get("commentId"))
                and isinstance(value.get("reviewInfo"), dict)
                and isinstance(value.get("userInfo"), dict)
            ):
                normalized = normalize_comment(value)
                if normalized["comment_id"]:
                    found.setdefault(normalized["comment_id"], value)
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(payload)
    return list(found.values())


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []

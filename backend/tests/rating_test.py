"""插件评分 + 问题反馈的端到端测试。

覆盖闭环：
    装过才能评分 / 只能留一条（改分不增条数）/ 分布统计
    装过才能提反馈 / 只有作者能收到并回复 / 回复后 resolved
    撤回评分后平均分清零

前置：后端在 127.0.0.1:8000 跑着（可用环境变量 YPT_BASE 换地址）。

用法（在 backend 目录）：
    python tests/rating_test.py
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import sys
import uuid
import zipfile
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.base import run_db  # noqa: E402

from app.db.base import AsyncSessionLocal  # noqa: E402
from app.models.plugin import Plugin, PluginStatus  # noqa: E402

BASE = os.environ.get("YPT_BASE", "http://127.0.0.1:8000").rstrip("/")
PASSWORD = "Passw0rd!2026"

ok_count = 0
fail_count = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok_count, fail_count
    if cond:
        ok_count += 1
        print(f"  [PASS] {name}")
    else:
        fail_count += 1
        print(f"  [FAIL] {name} {str(extra)[:300]}")


async def publish(slug: str) -> None:
    """直接改库把插件置为已上架（审核接口在这里不是被测对象）。"""
    from sqlalchemy import select

    async with AsyncSessionLocal() as session:
        row = (
            await session.execute(select(Plugin).where(Plugin.slug == slug))
        ).scalar_one_or_none()
        if row is not None:
            row.status = PluginStatus.ONLINE
            await session.commit()


def build_plugin_zip(slug: str) -> bytes:
    manifest = {
        "id": slug,
        "name": "评分测试插件",
        "version": "1.0.0",
        "runtime": "process",
        "entry": "main.py",
        "description": "只用于评分与反馈测试",
        "triggers": {"commands": ["/r"], "category": "tool"},
    }
    main_py = (
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    line = line.strip()\n"
        "    if not line:\n"
        "        continue\n"
        "    req = json.loads(line)\n"
        "    sys.stdout.write(json.dumps({'id': req.get('id'), 'reply': None}) + '\\n')\n"
        "    sys.stdout.flush()\n"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
        zf.writestr("main.py", main_py)
    return buf.getvalue()


def new_client() -> tuple[httpx.Client, dict, str]:
    """注册 + 登录一个全新账号，返回 (client, headers, username)。"""
    client = httpx.Client(base_url=BASE, timeout=40.0)
    username = f"rt_{uuid.uuid4().hex[:8]}"
    client.post("/api/v1/auth/register", json={"username": username, "password": PASSWORD})
    r = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    token = (r.json() or {}).get("access_token", "")
    return client, {"Authorization": f"Bearer {token}"}, username


def bind_bot(client: httpx.Client, headers: dict, prefix: str) -> int | None:
    appid = f"{prefix}{uuid.uuid4().hex[:10]}"
    r = client.post(
        "/api/v1/bots",
        json={"appid": appid, "secret": "S" * 32, "skip_verify": True, "remark": "评分测试"},
        headers=headers,
    )
    if r.status_code != 201:
        return None
    return (r.json().get("bot") or {}).get("id")


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=40.0)

    print("0) 三个账号：A 作者 / B 使用者 / C 路人")
    ra = new_client()
    ca, ha, name_a = ra
    rb = new_client()
    cb, hb, name_b = rb
    rc = new_client()
    cc, hc, name_c = rc
    check("A/B/C 都拿到令牌", all(h["Authorization"] != "Bearer " for h in (ha, hb, hc)),
          f"{ha} {hb} {hc}")

    print("1) A 上传插件并置为已上架")
    slug = f"rate-{uuid.uuid4().hex[:6]}"
    r = ca.post(
        "/api/v1/plugins/upload",
        files={"file": (f"{slug}.zip", build_plugin_zip(slug), "application/zip")},
        headers=ha,
    )
    check("上传插件", r.status_code == 201, r.text)
    plugin_id = r.json().get("id") if r.status_code == 201 else None
    if not plugin_id:
        print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
        return 2

    run_db(publish(slug))
    r = ca.get(f"/api/v1/plugins/market/{plugin_id}", headers=ha)
    check("已上架", r.status_code == 200 and r.json().get("status") == "online",
          r.text[:200])

    print("2) B 绑定机器人；装之前评分应被拒")
    bot_b = bind_bot(cb, hb, "1060")
    check("B 绑定机器人", bot_b is not None, "绑定失败")

    r = cb.post(f"/api/v1/plugins/{plugin_id}/ratings", json={"rating": 5, "comment": "先打个分"},
                headers=hb)
    check("未安装评分 → 400", r.status_code == 400, r.text[:200])
    check("提示是「安装后才能评分」", "安装后才能评分" in r.text, r.text[:200])

    r = cb.post("/api/v1/plugins/feedbacks",
                json={"plugin_id": plugin_id, "title": "没装就想提", "content": "试试"},
                headers=hb)
    check("未安装提反馈 → 400", r.status_code == 400, r.text[:200])

    print("3) B 安装插件")
    r = cb.post("/api/v1/plugins/install", json={"bot_id": bot_b, "plugin_id": plugin_id},
                headers=hb)
    check("安装插件", r.status_code == 201, r.text[:200])
    install_id = r.json().get("id") if r.status_code == 201 else None

    print("4) 评分：先 5 分，再改成 4 分")
    r = cb.post(f"/api/v1/plugins/{plugin_id}/ratings",
                json={"rating": 5, "comment": "好用，五星"}, headers=hb)
    check("首次评分成功", r.status_code == 200 and r.json().get("rating") == 5, r.text[:200])
    check("评分带用户名", r.json().get("username") == name_b, r.text[:200])

    r = cb.post(f"/api/v1/plugins/{plugin_id}/ratings",
                json={"rating": 4, "comment": "改一下，四星"}, headers=hb)
    check("改分成功", r.status_code == 200 and r.json().get("rating") == 4, r.text[:200])

    print("5) 评分汇总")
    r = cb.get(f"/api/v1/plugins/{plugin_id}/ratings", headers=hb)
    body = r.json() if r.status_code == 200 else {}
    check("汇总可读", r.status_code == 200, r.text[:200])
    check("只留一条评分", body.get("count") == 1, json.dumps(body, ensure_ascii=False)[:200])
    check("平均分 4.0", body.get("average") == 4.0, str(body.get("average")))
    dist = body.get("distribution") or {}
    check("分布 4 星 1 条", str(dist.get("4")) == "1", json.dumps(dist))
    check("分布含 5→1 全部档位", all(str(k) in dist for k in (1, 2, 3, 4, 5)), json.dumps(dist))
    items = body.get("items") or []
    check("最新评论里有我的评语",
          items and items[0].get("comment") == "改一下，四星", json.dumps(items, ensure_ascii=False)[:200])

    r = ca.get(f"/api/v1/plugins/market/{plugin_id}", headers=ha)
    check("插件表 rating 已刷新", r.status_code == 200 and r.json().get("rating") == 4.0,
          str((r.json() or {}).get("rating")))
    check("插件表 rating_count 已刷新", (r.json() or {}).get("rating_count") == 1,
          str((r.json() or {}).get("rating_count")))

    print("6) 我的评分")
    r = cb.get("/api/v1/plugins/ratings/mine", headers=hb)
    mine = r.json() if r.status_code == 200 else []
    check("我的评分列表可读", r.status_code == 200 and isinstance(mine, list), r.text[:200])
    check("列表里带插件名", any(m.get("plugin_name") == "评分测试插件" for m in mine),
          json.dumps(mine, ensure_ascii=False)[:200])

    print("7) 反馈：B 提 → A 收 → A 回复")
    r = cb.post("/api/v1/plugins/feedbacks",
                json={"plugin_id": plugin_id, "title": "配置项看不懂",
                      "content": "prefix 这个字段是干嘛的？"}, headers=hb)
    check("B 提交反馈", r.status_code == 201, r.text[:200])
    feedback_id = r.json().get("id") if r.status_code == 201 else None
    check("反馈初始 open", (r.json() or {}).get("status") == "open", r.text[:200])

    r = ca.get("/api/v1/plugins/feedbacks", params={"plugin_id": plugin_id}, headers=ha)
    rows = r.json() if r.status_code == 200 else []
    check("作者能查到反馈", r.status_code == 200 and any(f["id"] == feedback_id for f in rows),
          r.text[:200])

    r = cb.get("/api/v1/plugins/feedbacks", params={"plugin_id": plugin_id}, headers=hb)
    check("使用者看不到作者后台", r.status_code == 403, r.text[:200])

    r = ca.get("/api/v1/plugins/feedbacks", headers=ha)
    check("不传 plugin_id 返回我全部插件的反馈",
          r.status_code == 200 and any(f["id"] == feedback_id for f in r.json()), r.text[:200])

    if feedback_id:
        cs, _hs, _n = new_client()
        r = cs.patch(f"/api/v1/plugins/feedbacks/{feedback_id}", json={"reply": "路人甲回复"},
                     headers=_hs)
        check("非作者回复 → 403", r.status_code == 403, r.text[:200])

        r = ca.patch(f"/api/v1/plugins/feedbacks/{feedback_id}",
                     json={"reply": "prefix 是回复前缀，随便填"}, headers=ha)
        check("作者回复成功", r.status_code == 200, r.text[:200])
        check("回复后 resolved", (r.json() or {}).get("status") == "resolved", r.text[:200])
        check("回复内容已保存", "前缀" in ((r.json() or {}).get("reply") or ""), r.text[:200])
        check("记录了回复时间", bool((r.json() or {}).get("replied_at")), r.text[:200])

    print("8) 撤回评分")
    r = cb.delete(f"/api/v1/plugins/{plugin_id}/ratings", headers=hb)
    check("删除自己的评分", r.status_code == 204, r.text[:200])

    r = cb.get(f"/api/v1/plugins/{plugin_id}/ratings", headers=hb)
    body = r.json() if r.status_code == 200 else {}
    check("评分条数归 0", body.get("count") == 0, json.dumps(body, ensure_ascii=False)[:200])
    check("平均分归 0.0", body.get("average") == 0.0, str(body.get("average")))

    r = ca.get(f"/api/v1/plugins/market/{plugin_id}", headers=ha)
    check("插件表 rating_count 同步归 0", (r.json() or {}).get("rating_count") == 0,
          str((r.json() or {}).get("rating_count")))

    print("9) 没装过的 C 提反馈 → 400")
    r = cc.post("/api/v1/plugins/feedbacks",
                json={"plugin_id": plugin_id, "title": "路过问一句", "content": "这插件好玩吗"},
                headers=hc)
    check("C 未安装提反馈被拒", r.status_code == 400, r.text[:200])

    print("10) 清理")
    if install_id:
        r = cb.delete(f"/api/v1/plugins/installed/{install_id}", headers=hb)
        check("卸载插件", r.status_code == 204, r.text[:200])

    print(f"\n结果：通过 {ok_count}，失败 {fail_count}")
    return 0 if fail_count == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())

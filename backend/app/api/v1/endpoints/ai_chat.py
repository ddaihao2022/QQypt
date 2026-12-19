"""AI 对话：机器人配置 + 额度账户 + 额度包购买。

路径说明：这里刻意没用统一的 prefix，因为配置挂在 ``/bots/{id}/ai`` 下（和机器人资源同级），
额度挂在 ``/ai/*`` 下（账号级）。混用 prefix 会让前端拼出 ``/ai/bots/...`` 这种别扭路径。
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from datetime import datetime
from pathlib import Path

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_admin, get_current_user
from app.core.config import settings
from app.db.base import get_db
from app.models.ai_chat import (
    AIAnswerFeedback,
    AICreditPack,
    AIKnowledgeChunk,
    AIKnowledgeFAQ,
    AIKnowledgeFile,
    AIModel,
    AIUsageLog,
    BotAIConfig,
)
from app.models.billing import Order, OrderKind, OrderStatus
from app.models.bot import Bot
from app.models.user import User
from app.schemas.ai_chat import (
    AIAccountOut,
    AIAnswerFeedbackIn,
    AIAnswerFeedbackOut,
    AIBotConfigIn,
    AIBotConfigOut,
    AIKnowledgeFileUpdateIn,
    AIModelOut,
    AIPackBuyIn,
    AIPackBuyOut,
    AIPackOut,
    AITestIn,
    AITestOut,
    AIUsageLogOut,
)
from app.services import (
    ai_credits,
    ai_gateway,
    ai_personas,
    knowledge_embedding,
    knowledge_extract,
    knowledge_index,
    knowledge_rag,
    tokendance,
)

logger = logging.getLogger(__name__)
router = APIRouter()

#: 试跑限速：每账号每分钟最多 5 次。试跑不扣额度，靠它防刷。
_TEST_WINDOW = 60.0
_TEST_LIMIT = 5
_TEST_HITS: dict[int, list[float]] = {}


async def _owned_bot(bot_id: int, user: User, db: AsyncSession) -> Bot:
    bot = (
        await db.execute(select(Bot).where(Bot.id == bot_id, Bot.user_id == user.id))
    ).scalar_one_or_none()
    if bot is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="机器人不存在"
        )
    return bot


def _too_many_tests(user_id: int) -> bool:
    now = time.monotonic()
    hits = _TEST_HITS.setdefault(user_id, [])
    cutoff = now - _TEST_WINDOW
    while hits and hits[0] < cutoff:
        hits.pop(0)
    if len(hits) >= _TEST_LIMIT:
        return True
    hits.append(now)
    return False


# ---------------------------------------------------------------- 机器人配置


@router.get("/bots/{bot_id}/ai", response_model=AIBotConfigOut, summary="读机器人 AI 配置")
async def get_bot_ai(
    bot_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await _owned_bot(bot_id, user, db)
    cfg = await ai_gateway.load_config(db, bot.id)
    balance = await ai_credits.balance_of(db, user.id)

    if cfg is None:
        # 没配过就给一份默认值，前端不用写两套逻辑
        payload = AIBotConfigIn().model_dump()
        return AIBotConfigOut(bot_id=bot.id, credit_balance=balance, **payload)

    return AIBotConfigOut(
        bot_id=bot.id,
        credit_balance=balance,
        **{k: getattr(cfg, k) for k in AIBotConfigIn.model_fields},
        updated_at=cfg.updated_at,
    )


@router.put("/bots/{bot_id}/ai", response_model=AIBotConfigOut, summary="保存机器人 AI 配置")
async def save_bot_ai(
    bot_id: int,
    payload: AIBotConfigIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await _owned_bot(bot_id, user, db)

    values = payload.model_dump()
    if payload.enabled and values.get("ai_source") == "tokendance":
        auth = await tokendance.get_authorization(db, user.id)
        if auth is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="请先在「AI 对话」连接 TokenDance 账号并完成授权，再启用 TokenDance AI",
            )
        if not (values.get("model_code") or "").strip():
            values["model_code"] = settings.TOKENDANCE_DEFAULT_MODEL
    elif payload.enabled:
        has_model = (
            await db.execute(
                select(AIModel.id)
                .where(
                    AIModel.enabled.is_(True),
                    AIModel.kind.notin_(("embedding", "rerank")),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if not has_model:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="平台还没有可用的对话模型，请联系管理员在后台配置",
            )

    cfg = await ai_gateway.load_config(db, bot.id)
    if cfg is None:
        cfg = BotAIConfig(bot_id=bot.id)
        db.add(cfg)

    for key, value in values.items():
        setattr(cfg, key, value)

    await db.commit()
    await db.refresh(cfg)

    balance = await ai_credits.balance_of(db, user.id)
    return AIBotConfigOut(
        bot_id=bot.id,
        credit_balance=balance,
        **{k: getattr(cfg, k) for k in AIBotConfigIn.model_fields},
        updated_at=cfg.updated_at,
    )


@router.post(
    "/bots/{bot_id}/ai/test", response_model=AITestOut, summary="试跑（不扣额度）"
)
async def test_bot_ai(
    bot_id: int,
    payload: AITestIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await _owned_bot(bot_id, user, db)

    if _too_many_tests(user.id):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"试跑太频繁，每分钟最多 {_TEST_LIMIT} 次",
        )

    result = await ai_gateway.preview(db, bot, payload.text)
    return AITestOut(**result)


def _sse(obj: dict) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"


@router.post(
    "/bots/{bot_id}/ai/test/stream",
    summary="试跑（SSE 流式，不扣额度）",
)
async def test_bot_ai_stream(
    bot_id: int,
    payload: AITestIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """和 /ai/test 一样不扣额度，只是把生成过程逐块推给前端。

    QQ 侧的机器人消息做不到流式（发出去就定稿，不能改），
    所以真正的「边生成边看」只在这里有意义 —— 调 prompt 时看模型的思考节奏。
    """
    bot = await _owned_bot(bot_id, user, db)

    if _too_many_tests(user.id):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"试跑太频繁，每分钟最多 {_TEST_LIMIT} 次",
        )

    async def event_stream():
        try:
            async for kind, data in ai_gateway.stream_preview(db, bot, payload.text):
                if kind == "delta":
                    yield _sse({"type": "delta", "text": data})
                elif kind == "meta":
                    # 结构化来源快照 + 命中/重排信息，先于 done 推给控制台
                    yield _sse({"type": "meta", **(data or {})})
                elif kind == "done":
                    tokens_in, tokens_out, full = data
                    yield _sse(
                        {
                            "type": "done",
                            "tokens_in": tokens_in,
                            "tokens_out": tokens_out,
                            "text": full,
                        }
                    )
                else:
                    yield _sse({"type": "error", "message": str(data)})
        except Exception as exc:  # noqa: BLE001 - 流一旦开始就不能 500 了
            logger.warning("试跑流式失败：%s", exc)
            yield _sse({"type": "error", "message": f"生成中断：{type(exc).__name__}"})

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            # nginx 默认会把响应缓冲起来，流式就变成「一次性吐出来」
            "X-Accel-Buffering": "no",
        },
    )


# ---------------------------------------------------------------- 管理端：内容审计


@router.get("/admin/ai/conversations", summary="AI 对话内容审计（管理员）")
async def admin_ai_conversations(
    bot_id: int | None = None,
    risk: str | None = Query(None, description="none / warn / blocked"),
    user_id: int | None = None,
    q: str | None = Query(None, description="在提问和回复里搜关键词"),
    skip: int = 0,
    limit: int = Query(50, ge=1, le=200),
    admin: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """查 AI 到底和用户说了什么。

    流式调用同样入库（``streamed=true``），「消息记录」里也能看到全文 ——
    审计的前提是内容留得下来，光有 token 数没法回溯。
    """
    cond = []
    if bot_id:
        cond.append(AIUsageLog.bot_id == bot_id)
    if user_id:
        cond.append(AIUsageLog.user_id == user_id)
    if risk in ("none", "warn", "blocked"):
        cond.append(AIUsageLog.risk_level == risk)
    if q:
        pattern = f"%{q}%"
        cond.append(
            or_(AIUsageLog.question.ilike(pattern), AIUsageLog.answer.ilike(pattern))
        )

    total = (
        await db.execute(select(func.count(AIUsageLog.id)).where(*cond))
    ).scalar() or 0

    rows = (
        await db.execute(
            select(AIUsageLog)
            .where(*cond)
            .order_by(AIUsageLog.id.desc())
            .offset(skip)
            .limit(limit)
        )
    ).scalars().all()

    # 名字批量查，避免 N+1
    bot_ids = {r.bot_id for r in rows if r.bot_id}
    user_ids = {r.user_id for r in rows if r.user_id}
    bot_names: dict[int, str] = {}
    if bot_ids:
        bots = (
            await db.execute(select(Bot).where(Bot.id.in_(bot_ids)))
        ).scalars().all()
        bot_names = {b.id: (b.remark or b.bot_name or b.bot_appid) for b in bots}
    user_names: dict[int, str] = {}
    if user_ids:
        users = (
            await db.execute(select(User).where(User.id.in_(user_ids)))
        ).scalars().all()
        user_names = {u.id: u.username for u in users}

    # 风险统计按当前筛选条件算（不受分页影响）
    stat_rows = (
        await db.execute(
            select(AIUsageLog.risk_level, func.count(AIUsageLog.id))
            .where(*cond)
            .group_by(AIUsageLog.risk_level)
        )
    ).all()
    stats = {str(k or "none"): int(v) for k, v in stat_rows}

    return {
        "total": int(total),
        "stats": {
            "total": int(total),
            "none": stats.get("none", 0),
            "warn": stats.get("warn", 0),
            "blocked": stats.get("blocked", 0),
        },
        "items": [
            {
                "id": r.id,
                "bot_id": r.bot_id,
                "bot_name": bot_names.get(r.bot_id, f"#{r.bot_id}"),
                "user_id": r.user_id,
                "username": user_names.get(r.user_id, f"#{r.user_id}"),
                "scene": r.scene,
                "asker": r.asker,
                "question": r.question or "",
                "answer": r.answer or "",
                "risk_level": r.risk_level or "none",
                "risk_reason": r.risk_reason or "",
                "tokens_in": int(r.tokens_in or 0),
                "tokens_out": int(r.tokens_out or 0),
                "cost_tokens": int(r.cost_tokens or 0),
                "streamed": bool(r.streamed),
                "ok": bool(r.ok),
                "error": r.error or "",
                "kb_mode": r.kb_mode or "off",
                "kb_hit": bool(r.kb_hit),
                "rerank_used": bool(r.rerank_used),
                "citations": _citations_from_log(r.kb_citations),
                "created_at": r.created_at,
            }
            for r in rows
        ],
    }


# ---------------------------------------------------------------- 人设与知识库


@router.get("/ai/personas", summary="内置人设模板")
async def get_personas(user: User = Depends(get_current_user)):
    """常用角色设定。选中后填进输入框，用户还能继续改。"""
    return ai_personas.list_personas()


def _store_chunks(db, bot_id: int, file_id: int, text: str) -> int:
    """把提取出的正文切块入库，供大知识库检索用。

    小知识库用不到这些块（走全量拼接），但还是存：
    资料是会长大的，等超过阈值再回头给历史文件补切块，代码要多一堆补数据逻辑。
    """
    from app.services import knowledge_rag

    chunks = knowledge_rag.split_text(text)
    for i, piece in enumerate(chunks):
        db.add(
            AIKnowledgeChunk(
                bot_id=bot_id,
                file_id=file_id,
                idx=i,
                text=piece,
                chars=len(piece),
                tokens=knowledge_rag.tokens_to_str(piece),
            )
        )
    return len(chunks)


def _content_hash(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


async def _ingest_file(
    db: AsyncSession, bot_id: int, name: str, raw: bytes
) -> dict:
    """摄取单个文件：提取 → 指纹比对 → 新增或只替换这个文件的分块。

    增量语义：
    - 同一机器人下同名文件、内容指纹相同 → 直接跳过（不新建、不重建索引）；
    - 同名但内容变了 → 更新原记录，只清掉这个文件的旧分块/FAQ 并重建它的分块；
      其它文件的向量与索引原封不动，后续建索引只补新块（incremental）；
    - 新文件名 → 新增文件与分块。
    保留原文件的 enabled 状态：内容更新不等于用户想重新启用一份已停用资料。
    """
    text = knowledge_extract.extract(name, raw)
    ext = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
    digest = _content_hash(text)
    existing = (
        await db.execute(
            select(AIKnowledgeFile)
            .where(
                AIKnowledgeFile.bot_id == bot_id,
                AIKnowledgeFile.filename == name,
            )
            .order_by(AIKnowledgeFile.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()

    if existing is not None:
        same_content = existing.content_hash == digest or (
            not existing.content_hash and (existing.content or "") == text
        )
        if same_content:
            if not existing.content_hash:
                existing.content_hash = digest
            if existing.updated_at is None:
                existing.updated_at = existing.created_at
            await db.flush()
            return {
                "ok": True,
                "id": existing.id,
                "filename": existing.filename,
                "size_bytes": int(existing.size_bytes or 0),
                "chars": int(existing.chars or 0),
                "enabled": bool(existing.enabled),
                "unchanged": True,
                "updated": False,
                "chunks_added": 0,
            }

        # 内容变了：只替换本文件的分块与 FAQ；其它文件及其向量完全不动
        await db.execute(
            delete(AIKnowledgeFAQ).where(AIKnowledgeFAQ.file_id == existing.id)
        )
        await db.execute(
            delete(AIKnowledgeChunk).where(AIKnowledgeChunk.file_id == existing.id)
        )
        existing.ext = ext[:16]
        existing.size_bytes = len(raw)
        existing.chars = len(text)
        existing.content = text
        existing.content_hash = digest
        existing.updated_at = datetime.utcnow()
        await db.flush()
        added = _store_chunks(db, bot_id, existing.id, text)
        await db.flush()
        return {
            "ok": True,
            "id": existing.id,
            "filename": existing.filename,
            "size_bytes": int(existing.size_bytes or 0),
            "chars": int(existing.chars or 0),
            "enabled": bool(existing.enabled),
            "unchanged": False,
            "updated": True,
            "chunks_added": added,
        }

    now = datetime.utcnow()
    row = AIKnowledgeFile(
        bot_id=bot_id,
        filename=name,
        ext=ext[:16],
        size_bytes=len(raw),
        chars=len(text),
        content=text,
        content_hash=digest,
        enabled=True,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    await db.flush()          # 先拿到 id，切块要引用它
    added = _store_chunks(db, bot_id, row.id, text)
    await db.flush()
    return {
        "ok": True,
        "id": row.id,
        "filename": row.filename,
        "size_bytes": int(row.size_bytes or 0),
        "chars": int(row.chars or 0),
        "enabled": True,
        "unchanged": False,
        "updated": False,
        "chunks_added": added,
    }


@router.get("/bots/{bot_id}/ai/knowledge", summary="知识库文件列表")
async def list_knowledge(
    bot_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """只回元信息，不回正文 —— 一份资料几十 KB，全部返回会把页面拖死。"""
    bot = await _owned_bot(bot_id, user, db)
    rows = (
        await db.execute(
            select(AIKnowledgeFile)
            .where(AIKnowledgeFile.bot_id == bot.id)
            .order_by(AIKnowledgeFile.id.desc())
        )
    ).scalars().all()
    # 文件级索引进度用 GROUP BY 一次查完，避免每行再查一次（N+1）
    chunk_counts = {
        int(fid): int(n or 0)
        for fid, n in (
            await db.execute(
                select(AIKnowledgeChunk.file_id, func.count(AIKnowledgeChunk.id))
                .where(AIKnowledgeChunk.bot_id == bot.id)
                .group_by(AIKnowledgeChunk.file_id)
            )
        ).all()
    }
    emb_model = await ai_gateway.load_embedding_model(db)
    indexed_stmt = select(
        AIKnowledgeChunk.file_id, func.count(AIKnowledgeChunk.id)
    ).where(AIKnowledgeChunk.bot_id == bot.id)
    if emb_model is not None:
        indexed_stmt = indexed_stmt.where(AIKnowledgeChunk.embedding.is_not(None))
    else:
        indexed_stmt = indexed_stmt.where(AIKnowledgeChunk.indexed_at.is_not(None))
    indexed_counts = {
        int(fid): int(n or 0)
        for fid, n in (
            await db.execute(indexed_stmt.group_by(AIKnowledgeChunk.file_id))
        ).all()
    }
    faq_counts = {
        int(fid): int(n or 0)
        for fid, n in (
            await db.execute(
                select(AIKnowledgeFAQ.file_id, func.count(AIKnowledgeFAQ.id))
                .where(AIKnowledgeFAQ.bot_id == bot.id)
                .group_by(AIKnowledgeFAQ.file_id)
            )
        ).all()
    }
    return {
        "items": [
            {
                "id": r.id,
                "filename": r.filename,
                "ext": r.ext or "",
                "size_bytes": int(r.size_bytes or 0),
                "chars": int(r.chars or 0),
                "created_at": r.created_at,
                "updated_at": r.updated_at or r.created_at,
                "enabled": bool(r.enabled),
                "chunks": chunk_counts.get(int(r.id), 0),
                "indexed_chunks": indexed_counts.get(int(r.id), 0),
                "faq_count": faq_counts.get(int(r.id), 0),
            }
            for r in rows
        ],
        # total_chars 只算启用文件：这是实际进入提示词/检索口径的字数
        "total_chars": sum(int(r.chars or 0) for r in rows if r.enabled),
        "all_chars": sum(int(r.chars or 0) for r in rows),
        "enabled_count": sum(1 for r in rows if r.enabled),
        "total_count": len(rows),
    }


@router.post("/bots/{bot_id}/ai/knowledge", summary="上传知识库文件")
async def upload_knowledge(
    bot_id: int,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """支持 txt / md / csv / json / pdf / docx / xlsx，提取文字后存库。

    不落原文件：知识库只需要文字，存二进制只会占空间还得额外清理。
    """
    bot = await _owned_bot(bot_id, user, db)

    raw = await file.read()
    # 浏览器偶尔会把路径塞进 filename，取最后一段
    name = Path(file.filename or "未命名").name[:200]

    try:
        result = await _ingest_file(db, bot.id, name, raw)
    except knowledge_extract.ExtractError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    await db.commit()

    logger.info(
        "机器人 %s 上传知识库文件 %s（%s 字，%s）",
        bot.id,
        name,
        result["chars"],
        "内容未变，跳过" if result["unchanged"] else "已更新" if result["updated"] else "新增",
    )
    return result


@router.post("/bots/{bot_id}/ai/knowledge/batch", summary="批量上传知识库文件")
async def upload_knowledge_batch(
    bot_id: int,
    files: list[UploadFile] = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """一次传多个文件（选文件夹时会一次给几十个）。

    逐个提取、**单个失败不影响其他** —— 一批里有一个不支持的格式，
    不该让另外九个白传。
    """
    bot = await _owned_bot(bot_id, user, db)

    results: list[dict] = []
    ok_count = 0
    unchanged_count = 0
    updated_count = 0

    for item in files[:100]:  # 防一次传几千个把内存打满
        name = Path(item.filename or "未命名").name[:200]
        raw = await item.read()
        try:
            result = await _ingest_file(db, bot.id, name, raw)
        except knowledge_extract.ExtractError as exc:
            results.append({"filename": name, "ok": False, "error": str(exc)})
            continue
        ok_count += 1
        unchanged_count += 1 if result.get("unchanged") else 0
        updated_count += 1 if result.get("updated") else 0
        results.append(result)

    await db.commit()
    logger.info("机器人 %s 批量上传 %s 个文件，成功 %s", bot.id, len(results), ok_count)
    return {
        "ok": ok_count > 0,
        "ok_count": ok_count,
        "fail_count": len(results) - ok_count,
        "unchanged_count": unchanged_count,
        "updated_count": updated_count,
        "results": results,
    }


@router.post("/bots/{bot_id}/ai/knowledge/faq", summary="自动生成 FAQ（一批，增量）")
async def generate_knowledge_faq(
    bot_id: int,
    limit: int = Query(3, ge=1, le=8, description="本次处理几个分块"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """让对话模型按分块生成用户可能直接提问的 FAQ。

    只处理还没生成过 FAQ 的启用分块（``faq_indexed_at IS NULL``），成功与失败都会
    标记该块，避免一块坏数据卡死整批；新上传/内容更新的文件会自动成为待处理项，
    其它文件的 FAQ 原样保留，因此是增量生成而不是每次全量重建。
    """
    bot = await _owned_bot(bot_id, user, db)
    model = await ai_gateway.load_model(db, None)
    if model is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="平台上没有启用的对话模型，无法自动生成 FAQ",
        )
    from app.services import knowledge_faq

    result = await knowledge_faq.build_faq_batch(db, bot.id, model, limit)
    result["ok"] = True
    return result


@router.get("/bots/{bot_id}/ai/knowledge/faqs", summary="查看自动生成的 FAQ")
async def list_knowledge_faqs(
    bot_id: int,
    file_id: int | None = Query(None, description="只看某个文件"),
    limit: int = Query(100, ge=1, le=500),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await _owned_bot(bot_id, user, db)
    stmt = (
        select(AIKnowledgeFAQ, AIKnowledgeFile.filename)
        .join(AIKnowledgeFile, AIKnowledgeFile.id == AIKnowledgeFAQ.file_id)
        .where(AIKnowledgeFAQ.bot_id == bot.id)
    )
    if file_id is not None:
        stmt = stmt.where(AIKnowledgeFAQ.file_id == file_id)
    rows = (
        await db.execute(stmt.order_by(AIKnowledgeFAQ.id.desc()).limit(limit))
    ).all()
    return {
        "items": [
            {
                "id": faq.id,
                "file_id": faq.file_id,
                "filename": filename,
                "question": faq.question,
                "answer": faq.answer,
                "source_chunk_id": faq.source_chunk_id,
                "created_at": faq.created_at,
            }
            for faq, filename in rows
        ]
    }


@router.get("/bots/{bot_id}/ai/knowledge/index/status", summary="AI 索引状态")
async def knowledge_index_status(
    bot_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await _owned_bot(bot_id, user, db)
    return await knowledge_index.index_stats(db, bot.id)


@router.post("/bots/{bot_id}/ai/knowledge/index", summary="建 AI 索引（一批）")
async def build_knowledge_index(
    bot_id: int,
    limit: int = Query(6, ge=1, le=20, description="本次处理几块"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """给分块建检索索引。按平台配置自动选方式：

    - 配了 embedding 模型 → 算**向量**（语义检索，词不匹配也能命中）
    - 没配 → 让 LLM 打**同义词标签**（便宜，但只解决词表问题）

    为什么分批：一块一次调用要 1~2 秒，几十块一次跑完必然超时。
    """
    bot = await _owned_bot(bot_id, user, db)

    # 有向量模型就走向量，这是更彻底的方案
    emb_model = await ai_gateway.load_embedding_model(db)
    if emb_model is not None:
        result = await knowledge_embedding.build_vectors(
            db, bot.id, emb_model, max(limit, 8)
        )
        result["mode"] = "vector"
        result["ok"] = True
        return result

    model = await ai_gateway.load_model(db, None)
    if model is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="平台上没有可用的模型，无法建索引",
        )

    result = await knowledge_index.build_batch(db, bot.id, model, limit)
    result["mode"] = "keywords"
    result["ok"] = True
    return result


@router.post("/bots/{bot_id}/ai/knowledge/index/reset", summary="重置 AI 索引")
async def reset_knowledge_index(
    bot_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await _owned_bot(bot_id, user, db)
    n = await knowledge_index.reset_index(db, bot.id)
    return {"ok": True, "reset": n}


@router.patch("/bots/{bot_id}/ai/knowledge/{file_id}", summary="启用或停用知识库文件")
async def update_knowledge_file(
    bot_id: int,
    file_id: int,
    payload: AIKnowledgeFileUpdateIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """文件级启停（撤回/恢复）。

    停用是立即生效的软撤回：不改动/不清空分块、向量和 FAQ，下一次问答的所有召回
    与全量注入都会过滤掉它；重新启用后原有索引立刻恢复，无需再花成本重建。
    需要彻底删除请用 DELETE（级联清理分块与 FAQ）。
    """
    bot = await _owned_bot(bot_id, user, db)
    row = await db.get(AIKnowledgeFile, file_id)
    if row is None or row.bot_id != bot.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="文件不存在"
        )
    row.enabled = bool(payload.enabled)
    row.updated_at = datetime.utcnow()
    await db.commit()
    await db.refresh(row)
    return {
        "ok": True,
        "id": row.id,
        "filename": row.filename,
        "enabled": bool(row.enabled),
        "updated_at": row.updated_at,
    }


@router.delete("/bots/{bot_id}/ai/knowledge/{file_id}", summary="删除知识库文件")
async def delete_knowledge(
    bot_id: int,
    file_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    bot = await _owned_bot(bot_id, user, db)
    row = await db.get(AIKnowledgeFile, file_id)
    if row is None or row.bot_id != bot.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="文件不存在"
        )
    await db.delete(row)
    await db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- 额度账户


@router.get("/ai/account", response_model=AIAccountOut, summary="我的 AI 额度与用量")
async def get_account(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    data = await ai_credits.snapshot(db, user.id)
    return AIAccountOut(**data)


@router.get("/ai/overview", summary="AI 总览：额度 + 每台机器人的开关状态")
async def get_overview(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """侧栏「AI 对话」入口用：一次拿全，避免前端按机器人 N+1 拉配置。"""
    account = await ai_credits.snapshot(db, user.id)

    bots = (
        await db.execute(
            select(Bot).where(Bot.user_id == user.id).order_by(Bot.id.asc())
        )
    ).scalars().all()

    cfgs = {
        c.bot_id: c
        for c in (
            await db.execute(select(BotAIConfig))
        ).scalars().all()
    }

    month_start = datetime.utcnow().replace(
        day=1, hour=0, minute=0, second=0, microsecond=0
    )
    usage_rows = (
        await db.execute(
            text(
                "SELECT bot_id, COALESCE(SUM(cost_tokens), 0) AS cost, COUNT(*) AS calls "
                "FROM ai_usage_logs WHERE user_id = :uid AND created_at >= :since "
                "GROUP BY bot_id"
            ),
            {"uid": user.id, "since": month_start},
        )
    ).all()
    usage = {int(r[0]): (int(r[1]), int(r[2])) for r in usage_rows}

    items = []
    for b in bots:
        cfg = cfgs.get(b.id)
        cost, calls = usage.get(b.id, (0, 0))
        items.append(
            {
                "bot_id": b.id,
                "name": b.remark or b.bot_name or b.bot_appid,
                "appid": b.bot_appid,
                "online": b.callback_verified or b.ws_status == "online",
                "enabled": bool(cfg.enabled) if cfg else False,
                "model_code": (cfg.model_code if cfg else None),
                "ai_source": (cfg.ai_source if cfg else "tokendance"),
                "context_turns": int(cfg.context_turns) if cfg else 0,
                "month_cost": cost,
                "month_calls": calls,
            }
        )

    return {"account": account, "bots": items}


@router.get("/ai/models", response_model=list[AIModelOut], summary="可选模型（不含密钥）")
async def list_models(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(AIModel)
            .where(
                AIModel.enabled.is_(True),
                AIModel.kind.notin_(("embedding", "rerank")),
            )
            .order_by(AIModel.sort_order.asc(), AIModel.id.asc())
        )
    ).scalars().all()
    return [
        AIModelOut(code=r.code, name=r.name, vendor=r.vendor or "") for r in rows
    ]


@router.get("/ai/packs", response_model=list[AIPackOut], summary="可买的额度包")
async def list_packs(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # 旧 QBot AI 额度包购买已由 TokenDance 替代，默认不再售卖；历史余额/流水保留只读
    if not settings.AI_CREDIT_PURCHASE_ENABLED:
        return []
    rows = (
        await db.execute(
            select(AICreditPack)
            .where(AICreditPack.enabled.is_(True))
            .order_by(AICreditPack.sort_order.asc(), AICreditPack.id.asc())
        )
    ).scalars().all()

    out: list[AIPackOut] = []
    for row in rows:
        total = int(row.tokens or 0) + int(row.bonus or 0)
        price = round(float(row.price or 0.0), 2)
        out.append(
            AIPackOut(
                id=row.id,
                code=row.code,
                name=row.name,
                tokens=int(row.tokens or 0),
                bonus=int(row.bonus or 0),
                price=price,
                tagline=row.tagline or "",
                highlight=bool(row.highlight),
                price_per_million=round(price / total * 1_000_000, 2) if total else 0.0,
            )
        )
    return out


@router.post(
    "/ai/packs/{pack_id}/buy",
    response_model=AIPackBuyOut,
    summary="下单购买额度包（直接拉起收银台）",
)
async def buy_pack(
    pack_id: int,
    payload: AIPackBuyIn,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """建单 + 直接拿支付信息，和充值 / 套餐购买走完全同一条链路。

    不再强制「先充钱包再买」：扫码付完，网关回调时 ``_fulfill`` 的 ``ai_pack``
    分支会把额度直接记到账户上。

    想用余额支付的，前端拿返回的 ``order_id`` 调
    ``POST /api/v1/billing/orders/{order_id}/pay-with-balance`` 即可 ——
    那条路径会显式扣一次余额并履约，不会和网关回调重复扣。
    """
    from app.api.v1.endpoints.billing import _ask_gateway, _mark_paid_and_fulfill

    if not settings.AI_CREDIT_PURCHASE_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="QBot AI 额度包购买已停用。请在「AI 对话」连接 TokenDance，使用自己的 TokenDance 账户按量计费。",
        )

    pack = await db.get(AICreditPack, pack_id)
    if pack is None or not pack.enabled:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="额度包不存在或已下架"
        )

    quantity = int(payload.quantity)
    unit_price = round(float(pack.price or 0.0), 2)
    total_price = round(unit_price * quantity, 2)
    grant_tokens = (int(pack.tokens or 0) + int(pack.bonus or 0)) * quantity

    order = Order(
        order_no=Order.generate_no(),
        user_id=user.id,
        kind=OrderKind.AI_PACK.value,
        target_id=pack.id,
        # 快照里要留下「哪个包、几份」，履约时只认快照，不再回查商品价格
        target_snapshot=json.dumps(
            {
                "pack_id": pack.id,
                "code": pack.code,
                "name": pack.name,
                "tokens": int(pack.tokens or 0),
                "bonus": int(pack.bonus or 0),
                "quantity": quantity,
            },
            ensure_ascii=False,
        ),
        title=f"AI 额度包 · {pack.name} × {quantity}",
        amount=total_price,
        discount=1.0,
        final_amount=total_price,
        status=OrderStatus.PENDING.value,
        provider="yipay",
        channel=payload.channel,
    )
    db.add(order)
    await db.commit()
    await db.refresh(order)

    balance = await ai_credits.balance_of(db, user.id)

    # 0 元的包（赠送/活动）不走网关，直接发货
    if total_price <= 0:
        await _mark_paid_and_fulfill(db, order)
        await db.commit()
        return AIPackBuyOut(
            ok=True,
            order_id=order.id,
            order_no=order.order_no,
            tokens=grant_tokens,
            balance=await ai_credits.balance_of(db, user.id),
            mode="free",
            amount=0.0,
            message=f"已到账 {grant_tokens:,} token",
        )

    try:
        info = await _ask_gateway(order, db, payload.channel, request)
    except Exception as exc:  # noqa: BLE001 - 网关挂了不能把订单搞丢
        logger.warning("AI 额度包下单失败（%s）：%s", order.order_no, exc)
        # 订单留着待支付，用户可联系客服人工确认，或稍后重新发起支付
        return AIPackBuyOut(
            ok=True,
            order_id=order.id,
            order_no=order.order_no,
            tokens=grant_tokens,
            balance=balance,
            mode="manual",
            amount=total_price,
            message="支付通道暂时不可用，订单已创建，请联系客服确认到账",
        )

    return AIPackBuyOut(
        ok=True,
        order_id=order.id,
        order_no=order.order_no,
        tokens=grant_tokens,
        balance=balance,
        mode=info.get("mode", "qrcode"),
        qr_text=info.get("qr_text"),
        pay_url=info.get("pay_url"),
        amount=total_price,
        message=info.get("message", ""),
    )


def _citations_from_log(raw: str | None) -> list[dict]:
    """把日志里的来源快照 JSON 解析成列表；老日志/坏数据安全降级为 []。"""
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return data if isinstance(data, list) else []


def _feedback_brief(fb: AIAnswerFeedback | None) -> AIAnswerFeedbackOut | None:
    if fb is None:
        return None
    return AIAnswerFeedbackOut(
        label=fb.label, note=fb.note, updated_at=fb.updated_at or fb.created_at
    )


def _usage_out(row: AIUsageLog, fb: AIAnswerFeedback | None = None) -> AIUsageLogOut:
    return AIUsageLogOut(
        id=row.id,
        bot_id=row.bot_id,
        scene=row.scene,
        model_code=row.model_code,
        tokens_in=int(row.tokens_in or 0),
        tokens_out=int(row.tokens_out or 0),
        cost_tokens=int(row.cost_tokens or 0),
        latency_ms=row.latency_ms,
        ok=bool(row.ok),
        error=row.error,
        created_at=row.created_at,
        question=row.question or "",
        answer=row.answer or "",
        kb_mode=row.kb_mode or "off",
        kb_hit=bool(row.kb_hit),
        kb_chunks=int(row.kb_chunks or 0),
        rerank_used=bool(row.rerank_used),
        retrieval_ms=row.retrieval_ms,
        citations=_citations_from_log(row.kb_citations),
        feedback=_feedback_brief(fb),
    )


@router.get("/ai/logs", response_model=list[AIUsageLogOut], summary="调用明细")
async def list_logs(
    bot_id: int | None = Query(None, description="只看某台机器人"),
    limit: int = Query(50, ge=1, le=200),
    skip: int = Query(0, ge=0),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(AIUsageLog, AIAnswerFeedback)
        .outerjoin(AIAnswerFeedback, AIAnswerFeedback.log_id == AIUsageLog.id)
        .where(AIUsageLog.user_id == user.id)
    )
    if bot_id is not None:
        stmt = stmt.where(AIUsageLog.bot_id == bot_id)
    rows = (
        await db.execute(
            stmt.order_by(AIUsageLog.id.desc()).offset(skip).limit(limit)
        )
    ).all()
    return [_usage_out(log, fb) for log, fb in rows]


@router.get("/ai/reports/knowledge", summary="知识库质量与 token 成本报表")
async def get_knowledge_report(
    bot_id: int | None = Query(None, description="只看某台机器人"),
    days: int = Query(30, ge=1, le=180, description="最近多少天（UTC 自然日回溯）"),
    recent_limit: int = Query(20, ge=0, le=100, description="最近问答标注列表条数"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """命中率、人工标注准确率、单次问答折合 token 成本。

    - 命中率分母是「走混合检索的大知识库问答」：模式 retrieval / fallback_full / miss；
      分子是 retrieval 命中。小库全量注入不算检索命中，单独有 full_injection_calls。
    - 准确率只基于用户/机主在报表里标了「正确/错误」的成功问答；没有标注就是 null，
      不用模型自评冒充。label_coverage 告诉你标注了多少，避免小样本误读。
    - 单次成本 = 折合 token（输入 + 输出×权重）÷ 成功问答数，原始输入/输出 token
      同时给出，便于换模型后对比。
    """
    if bot_id is not None:
        await _owned_bot(bot_id, user, db)
    from app.services import knowledge_analytics

    return await knowledge_analytics.build_report(
        db,
        user.id,
        bot_id=bot_id,
        days=days,
        recent_limit=recent_limit,
    )


@router.post(
    "/ai/logs/{log_id}/feedback",
    response_model=AIAnswerFeedbackOut,
    summary="标注问答是否正确",
)
async def set_answer_feedback(
    log_id: int,
    payload: AIAnswerFeedbackIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """机主对一条自己的 AI 问答标「正确/错误」，用于准确率报表；重复标注覆盖。"""
    from app.services import knowledge_analytics

    try:
        fb = await knowledge_analytics.upsert_feedback(
            db, user.id, log_id, payload.label, payload.note
        )
    except LookupError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="调用记录不存在"
        ) from exc
    await db.commit()
    await db.refresh(fb)
    return _feedback_brief(fb)


@router.delete("/ai/logs/{log_id}/feedback", summary="清除问答正确性标注")
async def clear_answer_feedback(
    log_id: int,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from app.services import knowledge_analytics

    cleared = await knowledge_analytics.delete_feedback(db, user.id, log_id)
    await db.commit()
    return {"ok": True, "cleared": bool(cleared)}

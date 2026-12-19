"""内置 AI 对话。

调用链：

    消息进来 → 场景/事件过滤 → 频控 → 每日上限 → 余额预检
             → 拼上下文 → 上游 /chat/completions → 扣额度 → 写明细 → 返回文本

和插件版的三个本质区别：

1. **没有用户自填 Key**：密钥在 ``ai_models`` 里加密存着，用户不需要也不该知道；
2. **上下文只在进程内**：30 分钟 TTL、最多 5000 个会话。重启即丢——
   对话类场景可以接受，为它引入 Redis 现阶段不值得；
3. **每次调用都记账**：扣了多少折合 token 写进 ``ai_usage_logs``，用户能自己查。

设计取舍：**先出结果，后扣费**。上游失败不能收费，所以扣减发生在调用返回之后；
余额预检只是为了避免「白调一次再发现没钱」，不是准确判断——真正的守卫在
``ai_credits.try_consume`` 的一条原子 UPDATE 里。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.crypto import decrypt_secret
from app.core.events import is_replyable
from app.models.ai_chat import (
    AIKnowledgeChunk,
    AIKnowledgeFAQ,
    AIKnowledgeFile,
    AIModel,
    AIUsageLog,
    BotAIConfig,
)
from app.services import ai_credits, ai_handoff, ai_knowledge_gaps, tokendance
from app.services.http_pool import get_http_client

logger = logging.getLogger(__name__)

__all__ = [
    "BLOCKED_FALLBACK",
    "answer",
    "build_system_prompt",
    "clear_answer_cache",
    "load_config",
    "load_filters",
    "load_model",
    "preview",
    "reset_runtime_state",
    "scan",
    "scan_blocked",
    "stream_answer",
    "stream_complete",
    "stream_preview",
    "system_text",
]

#: 回复命中拦截词时的默认替换话术（机器人可以用 blocked_text 覆盖）
BLOCKED_FALLBACK = (
    "⚠️ 内容涉及违规，已被安全策略拦截。本次对话已正常计费，请调整提问后重试。"
)

#: 命中替换类词时，跟在回复末尾的说明（让用户知道内容被处理过，不是模型抽风）
WARN_TAIL = "\n\n（部分内容涉及敏感词，已按安全策略处理）"


@dataclass
class _CachedAnswer:
    """一次成功知识库问答的可复用结果（进程内短期缓存，不落库）。"""

    final_text: str
    memory_text: str
    citations: list[dict]
    kb_mode: str
    kb_hit: bool
    kb_chunks: int


# ---------------------------------------------------------------- 敏感话题

#: 不该对外说的话题。这些内容常常就躺在用户上传的资料里
#: （成本结构、毛利测算、内部取舍），模型不会自己判断该不该说。
SENSITIVE_TOPICS = (
    "成本",
    "毛利",
    "利润",
    "净利",
    "进货价",
    "底价",
    "内部决策",
    "内部数据",
    "商业机密",
    "营业执照号",
    "其他客户",
    "员工薪资",
    "工资",
    "服务器配置",
    "数据库",
    "密钥",
    "源码",
)

#: 这段会被拼进每一次系统提示词。
#: 关键是最后一句「即使资料里有也不要说」—— 否则模型看到知识库里的成本表，
#: 会认为「资料里写了，那就可以答」。
SENSITIVE_POLICY = (
    "## 话题边界（优先级高于资料）\n"
    "以下话题**不要引用资料内容回答**，统一回复："
    "「这块不方便对外说明，具体可以联系客服了解」：\n"
    f"{'、'.join(SENSITIVE_TOPICS)}。\n"
    "即使资料里写了这些内容，也不要说出来 —— "
    "资料是内部用的，不代表可以对客户讲。\n"
    "被追问时不要解释「为什么不能说」，也不要暗示「我其实知道」，"
    "换话题或建议联系客服即可。"
)

# ---------------------------------------------------------------- 进程内状态

#: 每分钟频控窗口
_RATE_WINDOW = 60.0
_RATE: dict[int, list[float]] = {}

#: 多轮上下文：key → (最后活跃时间, 消息列表)
_HISTORY: "OrderedDict[str, tuple[float, list[dict]]]" = OrderedDict()
_HISTORY_TTL = 30 * 60
_HISTORY_MAX_KEYS = 5000

#: 知识库首问答案缓存：key(哈希) → (过期 monotonic 时间, 结果)。只在进程内，重启即清；
#: 保护隐私不跨机器人（key 含 bot_id），配置/文件/索引变化会改变 key 自动失效。
_ANSWER_CACHE: "OrderedDict[str, tuple[float, _CachedAnswer]]" = OrderedDict()


def reset_runtime_state() -> None:
    """清空进程内的频控与上下文（测试用）。"""
    _RATE.clear()
    _HISTORY.clear()
    clear_answer_cache()
    # 查询向量缓存与频控/上下文一样是进程内状态，重置运行时一并清掉
    try:
        from app.services import knowledge_embedding

        knowledge_embedding.clear_query_cache()
    except Exception:  # noqa: BLE001 - 清理缓存失败不影响主流程
        pass


def clear_answer_cache() -> None:
    """只清知识库问答缓存，保留对话上下文（测试/运维手动失效用）。"""
    _ANSWER_CACHE.clear()


def _too_fast(bot_id: int, limit_per_minute: int) -> bool:
    """滑动窗口限流。超限时不消耗计数，避免「被限流还把窗口撑满」。"""
    now = time.monotonic()
    bucket = _RATE.setdefault(bot_id, [])
    cutoff = now - _RATE_WINDOW
    while bucket and bucket[0] < cutoff:
        bucket.pop(0)
    if len(bucket) >= limit_per_minute:
        return True
    bucket.append(now)
    return False


def _hkey(bot_id: int, scene: str, openid: str | None) -> str:
    return f"{bot_id}:{scene}:{openid or ''}"


def _fit_history_budget(
    messages: list[dict], max_chars: int, max_message_chars: int
) -> list[dict]:
    """按总字符预算裁剪历史，从最新消息往前保留完整轮次。

    只带轮数限制不够：一条很长的旧回答就能让后续每次请求多出上万 token。
    这里先限制每条长度（避免一条超长回答挤掉所有轮次），再限制总字符数；
    预算耗尽时丢掉更老的消息，若开头剩下孤立的 assistant 也丢掉，保持 user 起始。
    """
    def _clip(message: dict) -> dict:
        content = str(message.get("content") or "")
        if max_message_chars > 0 and len(content) > max_message_chars:
            content = content[:max_message_chars].rstrip() + "…"
        return {"role": message.get("role") or "user", "content": content}

    if max_chars <= 0:
        return [_clip(message) for message in messages]

    kept_rev: list[dict] = []
    used = 0
    for message in reversed(messages):
        item = _clip(message)
        content = item["content"]
        if used + len(content) > max_chars:
            remaining = max_chars - used
            # 最新一条本身超预算时截断它；更老的条目则直接停手，不再截半句
            if not kept_rev and remaining > 1:
                item["content"] = content[: remaining - 1].rstrip() + "…"
                kept_rev.append(item)
            break
        kept_rev.append(item)
        used += len(content)

    history = list(reversed(kept_rev))
    while history and history[0].get("role") != "user":
        history.pop(0)
    return history


_CACHE_QUERY_TRIM = " \t\r\n\u3000，。！？!?、,.~～…"


def _normalize_cache_query(query: str) -> str:
    """缓存键用的轻量归一化：去首尾标点/压缩空白/英文小写，不改句内词序。"""
    normalized = re.sub(r"[\s\u3000]+", " ", (query or "").strip().lower())
    return normalized.strip(_CACHE_QUERY_TRIM)


def _answer_cache_ttl_seconds() -> float:
    try:
        return max(0.0, float(settings.AI_ANSWER_CACHE_TTL_SECONDS or 0))
    except (TypeError, ValueError):
        return 0.0


def _answer_cache_get(key: str) -> _CachedAnswer | None:
    item = _ANSWER_CACHE.get(key)
    if item is None:
        return None
    expires_at, entry = item
    if time.monotonic() >= expires_at:
        _ANSWER_CACHE.pop(key, None)
        return None
    _ANSWER_CACHE.move_to_end(key)
    return entry


def _answer_cache_put(key: str, entry: _CachedAnswer) -> None:
    if _answer_cache_ttl_seconds() <= 0:
        return
    try:
        max_entries = max(1, int(settings.AI_ANSWER_CACHE_MAX_ENTRIES or 512))
    except (TypeError, ValueError):
        max_entries = 512
    _ANSWER_CACHE[key] = (time.monotonic() + _answer_cache_ttl_seconds(), entry)
    _ANSWER_CACHE.move_to_end(key)
    while len(_ANSWER_CACHE) > max_entries:
        _ANSWER_CACHE.popitem(last=False)


def _answer_cache_drop(key: str) -> None:
    _ANSWER_CACHE.pop(key, None)


async def _answer_cache_key(
    session: AsyncSession,
    cfg: BotAIConfig,
    model: AIModel,
    query: str,
    bot_id: int,
) -> str | None:
    """生成知识库问答缓存键；不满足缓存条件返回 None（不查后续表）。

    只有启用知识库、有启用文件、问题非空且 TTL>0 才进入缓存逻辑。
    key 覆盖所有会改变答案的可见状态：机器人配置、模型、启用文件（内容指纹/字数/
    更新时间）、分块向量索引规模、FAQ 规模。上传/更新/启停/重建索引/生成 FAQ/
    改提示词或引用开关后 key 自动不同，旧缓存自然失效，不需要手工清。
    """
    if _answer_cache_ttl_seconds() <= 0:
        return None
    if not getattr(cfg, "knowledge_enabled", False):
        return None
    normalized = _normalize_cache_query(query)
    if not normalized:
        return None

    files = (
        await session.execute(
            select(
                AIKnowledgeFile.id,
                AIKnowledgeFile.enabled,
                AIKnowledgeFile.chars,
                AIKnowledgeFile.content_hash,
                AIKnowledgeFile.updated_at,
            )
            .where(AIKnowledgeFile.bot_id == bot_id)
            .order_by(AIKnowledgeFile.id.asc())
        )
    ).all()
    if not any(bool(row[1]) for row in files):
        return None
    file_sig = tuple(
        (
            int(row[0]),
            bool(row[1]),
            int(row[2] or 0),
            row[3] or "",
            row[4].isoformat() if row[4] is not None else "",
        )
        for row in files
    )
    chunk_row = (
        await session.execute(
            select(
                func.count(AIKnowledgeChunk.id),
                func.count(AIKnowledgeChunk.embedding),
                func.coalesce(func.max(AIKnowledgeChunk.id), 0),
            ).where(AIKnowledgeChunk.bot_id == bot_id)
        )
    ).one()
    faq_row = (
        await session.execute(
            select(
                func.count(AIKnowledgeFAQ.id),
                func.coalesce(func.max(AIKnowledgeFAQ.id), 0),
            ).where(AIKnowledgeFAQ.bot_id == bot_id)
        )
    ).one()
    handoff_cfg = await ai_handoff.load_config(session, bot_id)
    if handoff_cfg is not None and handoff_cfg.enabled:
        handoff_sig = (
            True,
            bool(handoff_cfg.ai_detect_enabled),
            handoff_cfg.keywords or "",
            handoff_cfg.reply_text or "",
            repr(handoff_cfg.updated_at),
        )
    else:
        handoff_sig = ("off",)
    state = (
        int(bot_id),
        normalized,
        (
            cfg.system_prompt or "",
            cfg.knowledge or "",
            bool(cfg.knowledge_enabled),
            _citation_output_enabled(cfg),
            int(cfg.max_tokens or 0),
            float(cfg.temperature if cfg.temperature is not None else 0.0),
            int(cfg.max_input_chars or 0),
            cfg.model_code or "",
            getattr(cfg, "ai_source", "tokendance") or "",
            repr(cfg.updated_at),
        ),
        (
            getattr(model, "id", None),
            model.code,
            model.upstream_model or "",
            model.base_url or "",
            int(model.max_tokens or 0),
        ),
        file_sig,
        tuple(int(value or 0) for value in chunk_row),
        tuple(int(value or 0) for value in faq_row),
        handoff_sig,
    )
    return hashlib.sha256(repr(state).encode("utf-8")).hexdigest()


def _history_of(key: str, turns: int) -> list[dict]:
    if turns <= 0:
        return []
    item = _HISTORY.get(key)
    if item is None:
        return []
    stamp, messages = item
    if time.monotonic() - stamp > _HISTORY_TTL:
        _HISTORY.pop(key, None)
        return []
    _HISTORY.move_to_end(key)
    return _fit_history_budget(
        messages[-(turns * 2):],
        int(settings.AI_HISTORY_CHAR_BUDGET or 0),
        int(settings.AI_HISTORY_MESSAGE_CHARS or 0),
    )


def _remember(key: str, question: str, answer: str, turns: int) -> None:
    if turns <= 0:
        return
    item = _HISTORY.get(key)
    messages = item[1] if item else []
    messages.append({"role": "user", "content": question})
    messages.append({"role": "assistant", "content": answer})
    # 只留最近 turns 轮，防止长会话把上下文撑爆
    if len(messages) > turns * 2:
        messages = messages[-(turns * 2):]
    _HISTORY[key] = (time.monotonic(), messages)
    _HISTORY.move_to_end(key)
    while len(_HISTORY) > _HISTORY_MAX_KEYS:
        _HISTORY.popitem(last=False)


# ---------------------------------------------------------------- 配置与模型


async def load_config(session: AsyncSession, bot_id: int) -> BotAIConfig | None:
    return (
        await session.execute(
            select(BotAIConfig).where(BotAIConfig.bot_id == bot_id)
        )
    ).scalar_one_or_none()


async def load_model(session: AsyncSession, code: str | None) -> AIModel | None:
    """按 code 取**对话**模型；没指定或该模型下架了，就用第一个启用的。

    ``kind == "embedding"`` 的模型只用来算向量，绝不能当对话模型选中 ——
    否则会拿 bge-m3 去调 /chat/completions，直接 400。
    """
    if code:
        row = (
            await session.execute(
                select(AIModel).where(
                    AIModel.code == code,
                    AIModel.enabled.is_(True),
                    AIModel.kind != "embedding",
                )
            )
        ).scalar_one_or_none()
        if row is not None:
            return row
    return (
        await session.execute(
            select(AIModel)
            .where(AIModel.enabled.is_(True), AIModel.kind != "embedding")
            .order_by(AIModel.sort_order.asc(), AIModel.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def load_embedding_model(session: AsyncSession) -> AIModel | None:
    """取出用于向量化的模型；没配就返回 None（检索退回关键词）。"""
    return (
        await session.execute(
            select(AIModel)
            .where(AIModel.enabled.is_(True), AIModel.kind == "embedding")
            .order_by(AIModel.sort_order.asc(), AIModel.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def _resolve_chat_model(session: AsyncSession, bot: Any, cfg: BotAIConfig):
    """按机器人配置选择 AI 服务：默认 TokenDance（用户自己的 OAuth 授权），
    仅显式 ``ai_source='platform'`` 的旧/内部配置走平台自有模型路径。

    TokenDance 未连接/需重新授权时抛 ``TokenDanceError``，消息可直接引导机器人主人。
    """
    if tokendance.provider_of(cfg) == "tokendance":
        return await tokendance.resolve_chat_model(session, bot, cfg)
    return await load_model(session, cfg.model_code)


def system_text(cfg: BotAIConfig, files_text: str = "") -> str:
    """把「人设 + 手填知识 + 上传文件 + 话题边界」拼成系统提示词。

    知识部分刻意写成「资料里没有就说不知道」，比单纯贴资料少很多编造。
    话题边界放在最后：模型对结论处的指令遵循度更高，
    而它恰恰是最容易被资料内容覆盖的一条。
    """
    parts: list[str] = []
    prompt = (cfg.system_prompt or "").strip()
    if prompt:
        parts.append(prompt)

    knowledge = (cfg.knowledge or "").strip()
    if knowledge:
        parts.append(f"### 补充说明\n{knowledge}")

    if files_text.strip():
        parts.append(f"### 知识库\n{files_text.strip()}")

    if len(parts) > 1:
        parts.append(
            "以上是你回答的依据，优先使用；资料里没有的内容直接说明不清楚，"
            "不要编造具体数字、链接、时间。"
        )
    elif not parts:
        parts.append(
            "你是一个乐于助人的聊天助手。回答简洁、准确、口语化，不要长篇大论。"
        )

    if files_text.strip() and _citation_output_enabled(cfg):
        # 只约束有资料来源的问答：让模型把「哪句话依据哪份资料」写在句末，
        # 由后处理解析出结构化引用；模型不写时也不会丢来源，见 attach_citations。
        parts.append(
            "## 引用规则（知识库）\n"
            "回答用到「知识库」里的资料时，在相关句末保留对应来源编号，例如 [S1]。"
            "只能使用资料里实际列出的编号；没采用的来源不要标。"
            "资料里没有的内容直接说明不清楚，不要编造来源、数字或承诺。"
        )

    # 永远放在最后：成本、毛利这类数据常常就躺在用户上传的资料里，
    # 不显式禁止的话模型看到「资料里写了」就会照念
    parts.append(SENSITIVE_POLICY)
    return "\n\n".join(parts)


#: system prompt 的字符上限。再长模型也抓不住重点，而且贵
MAX_SYSTEM_CHARS = 30_000


async def build_system_text(
    session: AsyncSession, cfg: BotAIConfig, query: str = ""
) -> str:
    """带上知识库的完整系统提示词（兼容旧调用，只返回提示词）。"""
    text, _context = await build_system_prompt(session, cfg, query)
    return text


async def build_system_prompt(
    session: AsyncSession,
    cfg: BotAIConfig,
    query: str = "",
    handoff: Any = None,
):
    """带上知识库的完整系统提示词，同时返回本次检索/注入的知识上下文。

    两个成本开关：

    1. **知识库关着就一个字都不拼** —— 上传了资料但没打算用的人很多，
       全量拼 10 万字的资料，每轮对话的输入 token 能到 10 万以上；
    2. **按体量自动选全量还是检索** —— 小知识库全量（检索会漏信息），
       大知识库切块检索（全量必然被截断，等于后面的没传）。
    """
    from app.services import knowledge_rag
    from app.services.knowledge_rag import KnowledgeContext

    context = KnowledgeContext()
    if getattr(cfg, "knowledge_enabled", False):
        total = await knowledge_rag.total_chars(session, cfg.bot_id)
        if total <= 0 or (query and knowledge_rag.is_smalltalk(query)):
            # 没有启用文件，或只是「你好/谢谢/哈哈」这类寒暄：
            # 不拼资料、不调用查询向量化/精排，省下整段知识上下文与检索延迟。
            context = KnowledgeContext(mode="off")
        elif total <= knowledge_rag.FULL_INJECT_LIMIT:
            context = await knowledge_rag.build_full_context(session, cfg.bot_id)
        else:
            retrieval = await knowledge_rag.retrieve_context(
                session, cfg.bot_id, query
            )
            context = retrieval
            if not retrieval.hit:
                # 检索零命中。最常见的原因是「词不匹配」：用户问「定价」，
                # 文档写的是「多少钱/价格/套餐」。这时候直接答「没查到」，
                # 用户会认为知识库白传了 —— 所以只要总量还在可控范围就退回全量。
                if total <= knowledge_rag.FALLBACK_FULL_LIMIT:
                    full_ctx = await knowledge_rag.build_full_context(
                        session, cfg.bot_id
                    )
                    if full_ctx.hit:
                        full_ctx.mode = "fallback_full"
                        full_ctx.latency_ms = retrieval.latency_ms
                        full_ctx.rerank_used = False
                        full_ctx.query = query
                        context = full_ctx
                    else:
                        # 极端的并发撤回：查询期间最后一份文件被停用
                        context = KnowledgeContext(mode="off")
                    logger.info(
                        "机器人 %s 检索未命中，退回全量拼接（%s 字）",
                        cfg.bot_id,
                        total,
                    )
                else:
                    context.mode = "miss"
                    context.hit = False
                    logger.info(
                        "机器人 %s 知识库 %s 字，本次提问没检索到相关内容",
                        cfg.bot_id,
                        total,
                    )

    # full / fallback_full 都带来源；off / miss 时 context.text 为空串
    text = system_text(cfg, context.text)
    if len(text) > MAX_SYSTEM_CHARS:
        logger.warning(
            "机器人 %s 的提示词过长（%s 字），已截断到 %s",
            cfg.bot_id,
            len(text),
            MAX_SYSTEM_CHARS,
        )
        text = text[:MAX_SYSTEM_CHARS] + "\n\n（资料过长，已截断）"
    # 人工接管判断规则放在截断之后，避免长知识库把关键规则裁掉
    instruction = ai_handoff.prompt_instruction(handoff)
    if instruction:
        text = text + instruction
    return text, context


def _citation_output_enabled(cfg) -> bool:
    """机器人级「输出参考资料」开关；缺省/空值按开启处理，兼容老配置。"""
    value = getattr(cfg, "citation_enabled", True)
    return True if value is None else bool(value)


def _attach_answer_sources(text: str, context, *, enabled: bool = True):
    """按开关处理最终答案的来源标注。

    enabled=False：只剥离模型可能写出的 [S#] 编号并返回空引用，不追加脚注；
    知识库检索照常进行，只是不把来源展示给用户。
    enabled=True：给答案加来源脚注，context 没有来源时原样返回。
    """
    from app.services import knowledge_rag

    if not text:
        return text, []
    if not enabled:
        return knowledge_rag.strip_source_markers(text), []
    if not context or not getattr(context, "sources", None):
        return text, []

    return knowledge_rag.attach_citations(text, context.sources)


def _kb_log_fields(context, citations: list[dict] | None = None) -> dict:
    """写 ai_usage_logs 时统一带上的知识库可观测字段。"""
    if context is None:
        return {}
    return {
        "kb_mode": getattr(context, "mode", "off") or "off",
        "kb_hit": bool(getattr(context, "hit", False)),
        "kb_chunks": int(getattr(context, "chunks", 0) or 0),
        "kb_citations": citations,
        "rerank_used": bool(getattr(context, "rerank_used", False)),
        "retrieval_ms": getattr(context, "latency_ms", None),
    }


# ---------------------------------------------------------------- 风险控制


async def load_filters(session: AsyncSession, bot_id: int) -> dict:
    """一次性把平台词和机器人词读进内存。

    流式回复要逐块扫描，每块查一次库的话，18 块就是 18 次往返，
    既拖慢输出又浪费连接池 —— 所以进来一次就够了。
    """
    from app.models.keyword import KeywordFilter
    from app.models.ops import GlobalFilter

    global_rows = (
        await session.execute(
            select(GlobalFilter).where(GlobalFilter.enabled.is_(True))
        )
    ).scalars().all()
    bot_rows = (
        await session.execute(
            select(KeywordFilter).where(
                KeywordFilter.bot_id == bot_id, KeywordFilter.enabled.is_(True)
            )
        )
    ).scalars().all()

    def norm(rows, prefer: str) -> list[dict]:
        out = []
        for r in rows:
            if not r.word:
                continue
            action = getattr(r.action, "value", r.action) or prefer
            out.append(
                {
                    "word": r.word,
                    "action": "replace" if str(action).lower() == "replace" else "block",
                    "replacement": getattr(r, "replacement", None),
                }
            )
        return out

    return {
        "global": norm(global_rows, "block"),
        "bot": norm(bot_rows, "block"),
    }


def scan_blocked(text: str, filters: dict) -> str | None:
    """流式途中只判「会不会被拦」——替换类词留到最后一片统一处理。

    返回命中的原因，没命中返回 None。中途只判 block 是因为：
    一发现要拦就得立刻刹车，不能等整段生成完（那时已经吐出半截了）。
    """
    if not text:
        return None
    for row in filters.get("global", []):
        if row["action"] == "block" and row["word"] in text:
            return f"命中平台拦截词「{row['word']}」"
    for row in filters.get("bot", []):
        if row["action"] == "block" and row["word"] in text:
            return f"命中机器人拦截词「{row['word']}」"
    return None


def scan(text: str, filters: dict) -> tuple[str, str, str | None]:
    """对 **AI 生成的回复** 做一遍敏感词检查。

    返回 ``(处理后的文本, risk_level, reason)``：

    - ``blocked``：命中拦截词，文本返回空串，调用方要换成兜底话术；
    - ``warn``：命中替换类词，文本已被替换；
    - ``none``：没命中。
    """
    if not text:
        return text, "none", None

    level = "none"
    reason: str | None = None

    for row in filters.get("global", []):
        if row["word"] not in text:
            continue
        if row["action"] == "replace" and row.get("replacement") is not None:
            text = text.replace(row["word"], row["replacement"] or "")
            level = "warn"
            reason = f"命中平台词「{row['word']}」，已替换"
            continue
        return "", "blocked", f"命中平台拦截词「{row['word']}」"

    for row in filters.get("bot", []):
        if row["word"] not in text:
            continue
        if row["action"] == "block":
            return "", "blocked", f"命中机器人拦截词「{row['word']}」"
        text = text.replace(row["word"], row.get("replacement") or "***")
        level = "warn"
        reason = f"命中机器人屏蔽词「{row['word']}」，已替换"

    return text, level, reason


# ---------------------------------------------------------------- 上游调用


def _upstream_headers(model, api_key: str, *, accept: str) -> dict:
    """组装上游请求头；TokenDance 模型按文档附带请求级应用归因与会话粘滞标识。"""
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": accept,
    }
    if tokendance.is_tokendance_model(model):
        headers["X-App-URL"] = settings.TOKENDANCE_APP_URL
        session_id = getattr(model, "_session_id", None)
        if session_id:
            headers["X-Session-ID"] = str(session_id)[:128]
    return headers


async def _complete(
    model: AIModel, messages: list[dict], cfg: BotAIConfig
) -> tuple[bool, str, int, int]:
    """调一次 OpenAI 兼容接口，返回 ``(成功?, 文本或错误, 输入 token, 输出 token)``。"""
    is_tokendance = tokendance.is_tokendance_model(model)
    # 记录本次响应头里的恢复动作/HTTP 状态，由主流程持久化并引导用户
    model._last_recovery_action = None
    model._last_http_status = None
    if is_tokendance:
        api_key = decrypt_secret(getattr(model, "_tokendance_key", "") or "")
    else:
        api_key = decrypt_secret(model.api_key or "")
    if not api_key:
        return (
            False,
            "TokenDance 授权密钥不可用，请重新连接" if is_tokendance else "平台未配置该模型的密钥",
            0,
            0,
        )

    base = (model.base_url or "").rstrip("/")
    if not base:
        return False, "模型未配置 base_url", 0, 0
    url = base if base.endswith("/chat/completions") else base + "/chat/completions"

    max_tokens = int(cfg.max_tokens or model.max_tokens or 800)
    temperature = float(cfg.temperature if cfg.temperature is not None else 0.7)

    payload = {
        "model": model.upstream_model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": max(0.0, min(2.0, temperature)),
        "stream": False,
    }
    headers = _upstream_headers(model, api_key, accept="application/json")

    try:
        # 复用进程级 keep-alive 连接池，省去每次对话重新 DNS/TCP/TLS 握手
        resp = await get_http_client().post(
            url,
            json=payload,
            headers=headers,
            timeout=float(model.timeout_seconds or 25),
        )
    except Exception as exc:  # noqa: BLE001 - 网络异常不能冒到分发链路
        return False, f"上游连接失败：{type(exc).__name__}", 0, 0

    if is_tokendance:
        model._last_http_status = resp.status_code
    if resp.status_code >= 400:
        if is_tokendance:
            action = (resp.headers.get("TokenDance-Recovery-Action") or "").strip().lower()
            model._last_recovery_action = action[:32] or None
        return False, f"上游返回 {resp.status_code}：{resp.text[:200]}", 0, 0

    try:
        body = resp.json()
    except ValueError:
        return False, "上游返回的不是 JSON", 0, 0

    choices = body.get("choices") or []
    if not choices:
        return False, "上游没有返回任何结果", 0, 0

    first = choices[0]
    message = first.get("message") or {}
    finish = first.get("finish_reason") or ""
    text = (message.get("content") or "").strip()

    usage = body.get("usage") or {}
    tokens_in = int(usage.get("prompt_tokens") or 0)
    tokens_out = int(usage.get("completion_tokens") or 0)

    if not text:
        # 推理模型的 reasoning token 也占输出预算，预算给小了正文就是空的。
        # 这种情况必须说清楚，否则用户只会看到「AI 不可用」而不知道调什么。
        detail = usage.get("completion_tokens_details") or {}
        reasoning = int(detail.get("reasoning_tokens") or 0)
        if reasoning > 0 or finish == "length":
            return (
                False,
                f"输出预算被推理占满（reasoning {reasoning} / 共 {tokens_out}，"
                f"finish={finish or '?'}）：把「单次回复上限」调到 1200 以上",
                tokens_in,
                tokens_out,
            )
        return False, "上游返回了空内容", tokens_in, tokens_out

    # 有些中转站不回 usage，按字符数粗略估（中文约 2 字符/token）
    if tokens_in <= 0:
        tokens_in = max(
            1,
            sum(len(str(m.get("content") or "")) for m in messages) // 2,
        )
    if tokens_out <= 0:
        tokens_out = max(1, len(text) // 2)

    return True, text, tokens_in, tokens_out


# ---------------------------------------------------------------- 用量统计


async def _calls_today(
    session: AsyncSession, bot_id: int, asker: str | None
) -> int:
    if not asker:
        return 0
    since = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    value = (
        await session.execute(
            select(func.count())
            .select_from(AIUsageLog)
            .where(
                AIUsageLog.bot_id == bot_id,
                AIUsageLog.asker == asker,
                AIUsageLog.created_at >= since,
            )
        )
    ).scalar()
    return int(value or 0)


# ---------------------------------------------------------------- 主入口


async def answer(
    session: AsyncSession, bot: Any, msg: Any
) -> tuple[str, str] | None:
    """分发链里调用。返回 ``(kind, content)`` 或 ``None``（表示不处理）。

    返回元组而不是 ``Reply``，是为了避免 ``dispatcher`` 与本模块互相 import。
    """
    cfg = await load_config(session, bot.id)
    if cfg is None or not cfg.enabled:
        return None

    # 群消息不 @ 机器人时 QQ 侧不会给「可回复」事件，这里再兜一层：
    # 通知类事件（入群、成员变动）不该触发对话，否则会莫名其妙刷屏。
    if not is_replyable(msg.event_type):
        return None

    scenes = [s.strip() for s in (cfg.scenes or "").split(",") if s.strip()]
    if scenes and msg.scene not in scenes:
        return None

    content = (msg.content or "").strip()
    if not content:
        return None
    limit_chars = int(cfg.max_input_chars or 500)
    if len(content) > limit_chars:
        content = content[:limit_chars]

    # 显式要求人工/命中转人工关键词：不依赖模型是否可用，直接通知人工并回复接管话术
    handoff_cfg = await ai_handoff.load_config(session, bot.id)
    handoff_keyword = ai_handoff.match_keyword(handoff_cfg, content)
    if handoff_keyword and ai_handoff.config_has_channel(handoff_cfg):
        extra_key = _hkey(bot.id, msg.scene, msg.user_openid or msg.group_openid)
        extra_turns = int(cfg.context_turns or 0)
        extra_history = _history_of(extra_key, extra_turns)
        handoff_reply = await ai_handoff.trigger_handoff(
            session, bot, msg, handoff_cfg,
            question=content, draft="", reason="keyword", keyword=handoff_keyword,
        )
        await ai_knowledge_gaps.record_handoff(
            session,
            user_id=bot.user_id,
            bot_id=bot.id,
            question=content,
            source_reason="handoff_keyword",
            kb_mode="off",
        )
        ai_credits.log_usage(
            session,
            user_id=bot.user_id,
            bot_id=bot.id,
            event_id=msg.event_id,
            scene=msg.scene,
            model_code=(cfg.model_code or "handoff")[:40],
            tokens_in=0,
            tokens_out=0,
            cost_tokens=0,
            latency_ms=0,
            ok=True,
            error=None,
            asker=msg.user_openid,
            question=content,
            answer=handoff_reply,
            streamed=False,
        )
        _remember(extra_key, content, handoff_reply, extra_turns)
        greeting = (cfg.greeting or "").strip()
        if greeting and not extra_history:
            handoff_reply = f"{greeting}\n{handoff_reply}"
        return ("text", handoff_reply)

    try:
        model = await _resolve_chat_model(session, bot, cfg)
    except tokendance.TokenDanceError as exc:
        logger.warning("机器人 %s TokenDance 不可用：%s", bot.id, exc.code)
        ai_credits.log_usage(
            session,
            user_id=bot.user_id,
            bot_id=bot.id,
            event_id=msg.event_id,
            scene=msg.scene,
            model_code=(cfg.model_code or "")[:40],
            tokens_in=0,
            tokens_out=0,
            cost_tokens=0,
            latency_ms=0,
            ok=False,
            error=f"TokenDance:{exc.code}",
            asker=msg.user_openid,
            question=content,
        )
        return ("text", str(exc))
    if model is None:
        logger.warning("机器人 %s 开启 AI 但平台上没有任何启用的模型", bot.id)
        return None
    is_tokendance = tokendance.is_tokendance_model(model)

    per_minute = int(cfg.per_bot_minute or 0)
    if per_minute > 0 and _too_fast(bot.id, per_minute):
        # 静默跳过：限流时出声反而会放大刷屏
        logger.info("机器人 %s 触发每分钟 AI 频控", bot.id)
        return None

    daily = int(cfg.per_user_daily or 0)
    used_today = await _calls_today(session, bot.id, msg.user_openid)
    if daily > 0 and used_today >= daily:
        return (
            "text",
            cfg.fallback or "今天的对话次数用完啦，明天再来找我吧。",
        )

    if not is_tokendance:
        balance = await ai_credits.balance_of(session, bot.user_id)
        if balance <= 0:
            return (
                "text",
                "AI 助手的额度已经用完，需要机主在「账户 → AI 额度」里充值后才能继续使用。",
            )

    key = _hkey(bot.id, msg.scene, msg.user_openid or msg.group_openid)
    turns = int(cfg.context_turns or 0)
    history = _history_of(key, turns)

    # 知识库首问缓存：相同问题 + 相同配置/资料状态在 TTL 内直接复用上次成功答案，
    # 不再调用上游模型、不扣 token（命中与普通回答一样写调用明细，便于审计/统计）。
    cache_started = time.perf_counter()
    cache_key = await _answer_cache_key(session, cfg, model, content, bot.id)
    if cache_key:
        cached = _answer_cache_get(cache_key)
        if cached is not None:
            cache_filters = await load_filters(session, bot.id)
            _scanned, cache_risk, _reason = scan(cached.final_text, cache_filters)
            if cache_risk == "none":
                cache_latency = int((time.perf_counter() - cache_started) * 1000)
                ai_credits.log_usage(
                    session,
                    user_id=bot.user_id,
                    bot_id=bot.id,
                    event_id=msg.event_id,
                    scene=msg.scene,
                    model_code=model.code,
                    tokens_in=0,
                    tokens_out=0,
                    cost_tokens=0,
                    latency_ms=cache_latency,
                    ok=True,
                    error=None,
                    asker=msg.user_openid,
                    question=content,
                    answer=cached.final_text,
                    risk_level="none",
                    risk_reason=None,
                    streamed=False,
                    kb_mode=cached.kb_mode,
                    kb_hit=cached.kb_hit,
                    kb_chunks=cached.kb_chunks,
                    kb_citations=[dict(c) for c in cached.citations],
                    rerank_used=False,
                    retrieval_ms=0,
                )
                _remember(key, content, cached.memory_text, turns)
                final_cached = cached.final_text
                greeting = (cfg.greeting or "").strip()
                if greeting and not history:
                    final_cached = f"{greeting}\n{final_cached}"
                logger.info(
                    "机器人 %s AI 回复命中知识库问答缓存（0 token，%sms）",
                    bot.id,
                    cache_latency,
                )
                return ("text", final_cached)
            # 缓存文本碰到新增过滤词：淘汰旧项，重新生成一遍过最新过滤规则
            _answer_cache_drop(cache_key)

    system_prompt, knowledge = await build_system_prompt(session, cfg, content, handoff=handoff_cfg)
    # 知识库已启用、大库检索零命中且没有兜底：记一条知识盲区，提示需要补资料
    if getattr(knowledge, "mode", "") == "miss":
        await ai_knowledge_gaps.record_miss(
            session,
            user_id=bot.user_id,
            bot_id=bot.id,
            question=content,
            kb_mode="miss",
        )
    messages: list[dict] = [
        {"role": "system", "content": system_prompt},
        *history,
        {"role": "user", "content": content},
    ]

    if is_tokendance:
        # TokenDance 会话粘滞：显式 X-Session-ID 让多轮请求稳定回到缓存端点，降低输入成本
        model._session_id = key
    started = time.perf_counter()
    ok, result, tokens_in, tokens_out = await _complete(model, messages, cfg)
    latency = int((time.perf_counter() - started) * 1000)

    if not ok:
        recovery_action = ""
        failure_error = result
        failure_reply = cfg.error_text or "AI 暂时不可用，稍等一下再试。"
        if is_tokendance:
            recovery_action = await tokendance.record_recovery(
                session, bot.user_id, model, result
            )
            failure_error = f"TokenDance[{recovery_action or 'error'}]: {result}"[:300]
            failure_reply = (
                tokendance.recovery_message(recovery_action, model_id=model.code)
                if recovery_action
                else failure_reply
            )
        ai_credits.log_usage(
            session,
            user_id=bot.user_id,
            bot_id=bot.id,
            event_id=msg.event_id,
            scene=msg.scene,
            model_code=model.code,
            tokens_in=0,
            tokens_out=0,
            cost_tokens=0,
            latency_ms=latency,
            ok=False,
            error=failure_error[:300],
            asker=msg.user_openid,
            **_kb_log_fields(knowledge),
        )
        logger.warning(
            "机器人 %s 调用 AI 失败（%s）：%s",
            bot.id,
            recovery_action or ("tokendance" if is_tokendance else "platform"),
            result,
        )
        return ("text", failure_reply)

    # AI 自己判断需要人工：不把 AI 草稿发给用户，通知人工带草稿作为参考
    cleaned_ai, need_handoff, handoff_reason = ai_handoff.should_handoff_ai(handoff_cfg, result)
    if need_handoff and ai_handoff.config_has_channel(handoff_cfg):
        handoff_reply = await ai_handoff.trigger_handoff(
            session, bot, msg, handoff_cfg,
            question=content, draft=cleaned_ai, reason=handoff_reason,
        )
        await ai_knowledge_gaps.record_handoff(
            session,
            user_id=bot.user_id,
            bot_id=bot.id,
            question=content,
            source_reason="handoff_ai",
            kb_mode=getattr(knowledge, "mode", "off") or "off",
        )
        if is_tokendance:
            await tokendance.mark_success(session, bot.user_id)
        ai_credits.log_usage(
            session,
            user_id=bot.user_id,
            bot_id=bot.id,
            event_id=msg.event_id,
            scene=msg.scene,
            model_code=model.code,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_tokens=0,
            latency_ms=latency,
            ok=True,
            error=None,
            asker=msg.user_openid,
            question=content,
            answer=handoff_reply,
            streamed=False,
            **_kb_log_fields(knowledge),
        )
        _remember(key, content, handoff_reply, turns)
        greeting = (cfg.greeting or "").strip()
        if greeting and not history:
            handoff_reply = f"{greeting}\n{handoff_reply}"
        return ("text", handoff_reply)

    weight = int(model.output_weight or 3)
    cost = max(1, tokens_in + tokens_out * weight)

    if is_tokendance:
        # TokenDance 模式由用户自己的 TokenDance 账户按量计费：不检查、不扣减 QBot AI 额度
        consumed = True
        await tokendance.mark_success(session, bot.user_id)
        remaining = await ai_credits.balance_of(session, bot.user_id)
        charged_cost = 0
    else:
        consumed, remaining = await ai_credits.try_consume(
            session,
            bot.user_id,
            cost,
            description=f"机器人「{bot.remark or bot.bot_name or bot.id}」调用 {model.name}",
        )
        charged_cost = cost if consumed else 0

    # 风险控制：AI 生成的内容同样要过一遍敏感词。
    # 入站已经过滤过一次，但模型自己「说」出来的东西没人管过 —— 这才是最危险的。
    filters = await load_filters(session, bot.id)
    cleaned, risk_level, risk_reason = scan(result, filters)
    citations: list[dict] = []
    citation_on = _citation_output_enabled(cfg)
    remember_text = cleaned
    if risk_level == "blocked":
        # 拦截照样计费：模型已经把 token 烧完了，成本客观存在
        final_text = (cfg.blocked_text or BLOCKED_FALLBACK).strip()
    else:
        base_text = cleaned + WARN_TAIL if risk_level == "warn" else cleaned
        # 来源脚注加在敏感词处理之后：模型只负责 [S1] 内联标记，
        # 文件和段落由服务端根据真实上下文生成，不会出现模型编造的文件名。
        final_text, citations = _attach_answer_sources(
            base_text, knowledge, enabled=citation_on
        )
        if not citation_on:
            # 关闭输出时，历史上下文也别留下 [S#] 标记喂给下一轮
            from app.services import knowledge_rag

            remember_text = knowledge_rag.strip_source_markers(cleaned)

    ai_credits.log_usage(
        session,
        user_id=bot.user_id,
        bot_id=bot.id,
        event_id=msg.event_id,
        scene=msg.scene,
        model_code=model.code,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        cost_tokens=charged_cost,
        latency_ms=latency,
        ok=consumed,
        error=None if consumed else "额度不足，未扣费",
        asker=msg.user_openid,
        question=content,
        answer=final_text,
        risk_level=risk_level,
        risk_reason=risk_reason,
        streamed=False,
        **_kb_log_fields(knowledge, citations),
    )

    if not consumed:
        return (
            "text",
            "AI 助手的额度刚刚被用完，需要机主充值后才能继续使用。",
        )

    # 上下文记清理后的正文：提示尾巴和替换标记别喂回模型
    _remember(key, content, remember_text, turns)

    # 只缓存「无历史上下文 + 知识命中 + 未触发风险处理 + 已扣费成功」的独立问答，
    # 带上下文的回答不写缓存，避免把依赖前文的结果泄漏给其它会话。
    if cache_key and not history and risk_level == "none" and knowledge.hit:
        _answer_cache_put(
            cache_key,
            _CachedAnswer(
                final_text=final_text,
                memory_text=remember_text,
                citations=[dict(c) for c in citations],
                kb_mode=knowledge.mode,
                kb_hit=True,
                kb_chunks=knowledge.chunks,
            ),
        )

    # 群里第一次说话时带一句招呼，后面的连续对话不再重复
    greeting = (cfg.greeting or "").strip()
    if greeting and not history:
        final_text = f"{greeting}\n{final_text}"

    logger.info(
        "机器人 %s AI 回复完成：%s tokens（折合 %s），余额 %s",
        bot.id,
        tokens_in + tokens_out,
        cost,
        remaining,
    )
    return ("text", final_text)


async def preview(
    session: AsyncSession, bot: Any, text: str
) -> dict:
    """控制台「试跑」：真调一次上游，不扣 QBot AI 额度、不写上下文。

    TokenDance 模式下使用该机器人主人自己的 OAuth Key，和正式回答一样计入 TokenDance
    账户用量（仍受路由层每分钟 5 次限流）；返回 provider/recovery_action 供控制台提示。
    """
    cfg = await load_config(session, bot.id)
    if cfg is None:
        return {"ok": False, "error": "这台机器人还没配置 AI 对话", "answer": ""}

    handoff_cfg = await ai_handoff.load_config(session, bot.id)
    query = (text or "").strip()
    handoff_keyword = ai_handoff.match_keyword(handoff_cfg, query)
    if handoff_keyword and ai_handoff.config_has_channel(handoff_cfg):
        return {
            "ok": True,
            "answer": ai_handoff.reply_text_of(handoff_cfg),
            "error": "",
            "provider": "tokendance",
            "recovery_action": "",
            "handoff_required": True,
            "handoff_reason": "keyword",
            "handoff_keyword": handoff_keyword,
            "handoff_draft": "",
            "tokens_in": 0,
            "tokens_out": 0,
            "cost_tokens": 0,
            "latency_ms": 0,
            "system_prompt": "",
            "citations": [],
        }

    try:
        model = await _resolve_chat_model(session, bot, cfg)
    except tokendance.TokenDanceError as exc:
        return {
            "ok": False,
            "error": str(exc),
            "answer": "",
            "provider": "tokendance",
            "recovery_action": exc.action or "",
        }
    if model is None:
        return {
            "ok": False,
            "error": "平台上没有启用的模型",
            "answer": "",
            "provider": "platform",
        }
    is_tokendance = tokendance.is_tokendance_model(model)
    provider = "tokendance" if is_tokendance else "platform"

    system_prompt, knowledge = await build_system_prompt(session, cfg, query, handoff=handoff_cfg)
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": query[: int(cfg.max_input_chars or 500)]},
    ]
    started = time.perf_counter()
    ok, result, tokens_in, tokens_out = await _complete(model, messages, cfg)
    latency = int((time.perf_counter() - started) * 1000)

    weight = int(model.output_weight or 3)
    recovery_action = ""
    error_text = "" if ok else result
    if is_tokendance:
        if ok:
            await tokendance.mark_success(session, bot.user_id)
            await session.commit()
        else:
            recovery_action = await tokendance.record_recovery(
                session, bot.user_id, model, result, commit=True
            )
            if recovery_action:
                error_text = tokendance.recovery_message(
                    recovery_action, model_id=model.code
                )
    answer_text = result if ok else ""
    handoff_required = False
    handoff_reason = ""
    handoff_keyword = ""
    handoff_draft = ""
    citations: list[dict] = []
    if ok:
        cleaned_ai, need_handoff, handoff_reason = ai_handoff.should_handoff_ai(handoff_cfg, result)
        if need_handoff and ai_handoff.config_has_channel(handoff_cfg):
            handoff_required = True
            handoff_draft = cleaned_ai[:1200]
            answer_text = ai_handoff.reply_text_of(handoff_cfg)
        else:
            answer_text, citations = _attach_answer_sources(
                cleaned_ai, knowledge, enabled=_citation_output_enabled(cfg)
            )
    return {
        "ok": ok,
        "answer": answer_text,
        "error": error_text,
        "model": model.name,
        "model_code": model.code,
        "provider": provider,
        "recovery_action": recovery_action,
        "handoff_required": handoff_required,
        "handoff_reason": handoff_reason,
        "handoff_keyword": handoff_keyword,
        "handoff_draft": handoff_draft,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "cost_tokens": (
            0
            if is_tokendance
            else (max(1, tokens_in + tokens_out * weight) if ok else 0)
        ),
        "latency_ms": latency,
        "system_prompt": messages[0]["content"],
        "citations": citations,
        **knowledge.meta(),
    }


# ---------------------------------------------------------------- 流式

#: 流式事件类型：
#:   ("delta", 文本增量)
#:   ("done",  (tokens_in, tokens_out, 完整文本))
#:   ("error", 错误说明)
StreamEvent = tuple[str, Any]


async def stream_complete(
    model: AIModel, messages: list[dict], cfg: BotAIConfig
):
    """流式调用上游，逐块产出文本增量。

    自己解 SSE 而不是引 openai SDK：只多几行，还能兼容那些不规范的转发站
    （有的不发 `[DONE]`、有的把 usage 放在最后一块、有的用 `data:` 不带空格）。
    """
    is_tokendance = tokendance.is_tokendance_model(model)
    model._last_recovery_action = None
    model._last_http_status = None
    if is_tokendance:
        api_key = decrypt_secret(getattr(model, "_tokendance_key", "") or "")
    else:
        api_key = decrypt_secret(model.api_key or "")
    if not api_key:
        yield (
            "error",
            "TokenDance 授权密钥不可用，请重新连接" if is_tokendance else "平台未配置该模型的密钥",
        )
        return

    base = (model.base_url or "").rstrip("/")
    if not base:
        yield ("error", "模型未配置 base_url")
        return
    url = base if base.endswith("/chat/completions") else base + "/chat/completions"

    payload = {
        "model": model.upstream_model,
        "messages": messages,
        "max_tokens": int(cfg.max_tokens or model.max_tokens or 800),
        "temperature": max(
            0.0,
            min(
                2.0,
                float(cfg.temperature if cfg.temperature is not None else 0.7),
            ),
        ),
        "stream": True,
        # 让上游在最后一块里带上 usage，省去自己估算
        "stream_options": {"include_usage": True},
    }
    headers = _upstream_headers(model, api_key, accept="text/event-stream")

    collected: list[str] = []
    tokens_in = 0
    tokens_out = 0

    try:
        async with get_http_client().stream(
            "POST",
            url,
            json=payload,
            headers=headers,
            timeout=float(model.timeout_seconds or 60),
        ) as resp:
            if is_tokendance:
                model._last_http_status = resp.status_code
            if resp.status_code >= 400:
                if is_tokendance:
                    action = (resp.headers.get("TokenDance-Recovery-Action") or "").strip().lower()
                    model._last_recovery_action = action[:32] or None
                body = await resp.aread()
                snippet = body[:200].decode("utf-8", "replace")
                yield ("error", f"上游返回 {resp.status_code}：{snippet}")
                return

            async for raw in resp.aiter_lines():
                line = (raw or "").strip()
                if not line or line.startswith(":"):
                    continue
                if not line.startswith("data:"):
                    continue
                chunk = line[5:].strip()
                if chunk == "[DONE]":
                    break
                try:
                    obj = json.loads(chunk)
                except ValueError:
                    continue

                usage = obj.get("usage") or {}
                if usage:
                    tokens_in = int(usage.get("prompt_tokens") or tokens_in)
                    tokens_out = int(usage.get("completion_tokens") or tokens_out)

                for choice in obj.get("choices") or []:
                    piece = (choice.get("delta") or {}).get("content")
                    if piece:
                        collected.append(piece)
                        yield ("delta", piece)
    except Exception as exc:  # noqa: BLE001 - 网络异常不能冒到调用方
        yield ("error", f"上游连接失败：{type(exc).__name__}")
        return

    text = "".join(collected).strip()
    if not text:
        yield ("error", "上游没有返回任何内容")
        return

    if tokens_in <= 0:
        tokens_in = max(
            1, sum(len(str(m.get("content") or "")) for m in messages) // 2
        )
    if tokens_out <= 0:
        tokens_out = max(1, len(text) // 2)

    yield ("done", (tokens_in, tokens_out, text))


async def stream_answer(session: AsyncSession, bot: Any, msg: Any):
    """流式版 ``answer()``：检查与计费完全一致，只是逐块产出。

    产出事件：
      ("delta", 文本增量)
      ("done",  (tokens_in, tokens_out, 完整文本))
      ("fallback", 兜底话术)   —— 额度不足 / 超日限
      ("error", 错误说明)
      ("skip", None)           —— 不该处理（未开启、场景不符、被频控）
    """
    cfg = await load_config(session, bot.id)
    if cfg is None or not cfg.enabled:
        yield ("skip", None)
        return
    if not is_replyable(msg.event_type):
        yield ("skip", None)
        return

    scenes = [s.strip() for s in (cfg.scenes or "").split(",") if s.strip()]
    if scenes and msg.scene not in scenes:
        yield ("skip", None)
        return

    content = (msg.content or "").strip()
    if not content:
        yield ("skip", None)
        return
    limit_chars = int(cfg.max_input_chars or 500)
    if len(content) > limit_chars:
        content = content[:limit_chars]

    # 显式人工关键词：不调用上游模型，直接接管并通知（后台投递不阻塞）
    handoff_cfg = await ai_handoff.load_config(session, bot.id)
    handoff_keyword = ai_handoff.match_keyword(handoff_cfg, content)
    if handoff_keyword and ai_handoff.config_has_channel(handoff_cfg):
        extra_key = _hkey(bot.id, msg.scene, msg.user_openid or msg.group_openid)
        extra_turns = int(cfg.context_turns or 0)
        handoff_reply = await ai_handoff.trigger_handoff(
            session, bot, msg, handoff_cfg,
            question=content, draft="", reason="keyword", keyword=handoff_keyword,
        )
        await ai_knowledge_gaps.record_handoff(
            session,
            user_id=bot.user_id,
            bot_id=bot.id,
            question=content,
            source_reason="handoff_keyword",
            kb_mode="off",
        )
        ai_credits.log_usage(
            session,
            user_id=bot.user_id,
            bot_id=bot.id,
            event_id=msg.event_id,
            scene=msg.scene,
            model_code=(cfg.model_code or "handoff")[:40],
            tokens_in=0,
            tokens_out=0,
            cost_tokens=0,
            latency_ms=0,
            ok=True,
            error=None,
            asker=msg.user_openid,
            question=content,
            answer=handoff_reply,
            streamed=True,
        )
        _remember(extra_key, content, handoff_reply, extra_turns)
        yield ("fallback", handoff_reply)
        return

    try:
        model = await _resolve_chat_model(session, bot, cfg)
    except tokendance.TokenDanceError as exc:
        logger.warning("机器人 %s TokenDance 不可用：%s", bot.id, exc.code)
        ai_credits.log_usage(
            session,
            user_id=bot.user_id,
            bot_id=bot.id,
            event_id=msg.event_id,
            scene=msg.scene,
            model_code=(cfg.model_code or "")[:40],
            tokens_in=0,
            tokens_out=0,
            cost_tokens=0,
            latency_ms=0,
            ok=False,
            error=f"TokenDance:{exc.code}",
            asker=msg.user_openid,
            question=content,
            streamed=True,
        )
        yield ("fallback", str(exc))
        return
    if model is None:
        yield ("skip", None)
        return
    is_tokendance = tokendance.is_tokendance_model(model)

    per_minute = int(cfg.per_bot_minute or 0)
    if per_minute > 0 and _too_fast(bot.id, per_minute):
        yield ("skip", None)
        return

    daily = int(cfg.per_user_daily or 0)
    used_today = await _calls_today(session, bot.id, msg.user_openid)
    if daily > 0 and used_today >= daily:
        yield ("fallback", cfg.fallback or "今天的对话次数用完啦，明天再来找我吧。")
        return

    if not is_tokendance and await ai_credits.balance_of(session, bot.user_id) <= 0:
        yield (
            "fallback",
            "AI 助手的额度已经用完，需要机主在「账户 → AI 额度」里充值后才能继续使用。",
        )
        return

    key = _hkey(bot.id, msg.scene, msg.user_openid or msg.group_openid)
    turns = int(cfg.context_turns or 0)
    prior_history = _history_of(key, turns)
    cache_started = time.perf_counter()
    cache_key = await _answer_cache_key(session, cfg, model, content, bot.id)
    if cache_key:
        cached = _answer_cache_get(cache_key)
        if cached is not None:
            cache_filters = await load_filters(session, bot.id)
            _scanned, cache_risk, _reason = scan(cached.final_text, cache_filters)
            if cache_risk == "none":
                cache_latency = int((time.perf_counter() - cache_started) * 1000)
                ai_credits.log_usage(
                    session,
                    user_id=bot.user_id,
                    bot_id=bot.id,
                    event_id=msg.event_id,
                    scene=msg.scene,
                    model_code=model.code,
                    tokens_in=0,
                    tokens_out=0,
                    cost_tokens=0,
                    latency_ms=cache_latency,
                    ok=True,
                    error=None,
                    asker=msg.user_openid,
                    question=content,
                    answer=cached.final_text,
                    risk_level="none",
                    risk_reason=None,
                    streamed=True,
                    kb_mode=cached.kb_mode,
                    kb_hit=cached.kb_hit,
                    kb_chunks=cached.kb_chunks,
                    kb_citations=[dict(c) for c in cached.citations],
                    rerank_used=False,
                    retrieval_ms=0,
                )
                _remember(key, content, cached.memory_text, turns)
                logger.info(
                    "机器人 %s 流式 AI 回复命中知识库问答缓存（0 token，%sms）",
                    bot.id,
                    cache_latency,
                )
                # 复用正常的 delta/done 协议：上游流式消费者无需感知缓存
                yield ("delta", cached.final_text)
                yield ("done", (0, 0, cached.final_text))
                return
            _answer_cache_drop(cache_key)
    system_prompt, knowledge = await build_system_prompt(session, cfg, content, handoff=handoff_cfg)
    # 知识库已启用、大库检索零命中且没有兜底：记一条知识盲区，提示需要补资料
    if getattr(knowledge, "mode", "") == "miss":
        await ai_knowledge_gaps.record_miss(
            session,
            user_id=bot.user_id,
            bot_id=bot.id,
            question=content,
            kb_mode="miss",
        )
    messages: list[dict] = [
        {"role": "system", "content": system_prompt},
        *prior_history,
        {"role": "user", "content": content},
    ]

    if is_tokendance:
        model._session_id = key
    started = time.perf_counter()
    collected: list[str] = []
    tokens_in = 0
    tokens_out = 0
    # 词表进内存：流式要逐块扫，每块查库撑不住
    filters = await load_filters(session, bot.id)
    risk_level = "none"
    risk_reason: str | None = None
    buffer_handoff = bool(
        handoff_cfg is not None
        and handoff_cfg.enabled
        and handoff_cfg.ai_detect_enabled
        and ai_handoff.config_has_channel(handoff_cfg)
    )

    async for kind, data in stream_complete(model, messages, cfg):
        if kind == "delta":
            collected.append(data)
            so_far = "".join(collected)
            # 边生成边判拦截：等整段生成完再拦，半截脏话已经发出去了
            hit = scan_blocked(so_far, filters)
            if hit:
                # 拦截也要计费：模型已经把 token 生成了，上游成本不会因为平台拦下就退回。
                # 这里拿不到上游 usage（流式要等最后的 chunk 才给），按已有内容估算。
                latency = int((time.perf_counter() - started) * 1000)
                est_in = max(
                    1,
                    sum(len(str(m.get("content") or "")) for m in messages) // 2,
                )
                est_out = max(1, len(so_far) // 2)
                weight_ = int(model.output_weight or 3)
                est_cost = max(1, est_in + est_out * weight_)
                if is_tokendance:
                    consumed_hit = True
                    await tokendance.mark_success(session, bot.user_id)
                    charged_hit = 0
                else:
                    consumed_hit, _ = await ai_credits.try_consume(
                        session,
                        bot.user_id,
                        est_cost,
                        description=(
                            f"机器人「{bot.remark or bot.bot_name or bot.id}」"
                            f"流式调用命中拦截（{model.name}）"
                        ),
                    )
                    charged_hit = est_cost if consumed_hit else 0
                ai_credits.log_usage(
                    session,
                    user_id=bot.user_id,
                    bot_id=bot.id,
                    event_id=msg.event_id,
                    scene=msg.scene,
                    model_code=model.code,
                    tokens_in=est_in,
                    tokens_out=est_out,
                    cost_tokens=charged_hit,
                    latency_ms=latency,
                    ok=consumed_hit,
                    error=None if consumed_hit else "额度不足，未扣费",
                    asker=msg.user_openid,
                    question=content,
                    # 记下**实际生成到这里**的内容，这就是审计要看的
                    answer=so_far[:4000],
                    risk_level="blocked",
                    risk_reason=hit,
                    streamed=True,
                    **_kb_log_fields(knowledge),
                )
                yield ("blocked", hit)
                return
            if not buffer_handoff:
                yield ("delta", data)
        elif kind == "done":
            tokens_in, tokens_out, _full = data
        else:  # error
            latency = int((time.perf_counter() - started) * 1000)
            error_text = str(data)
            recovery_action = ""
            result_kind, result_payload = "error", error_text
            if is_tokendance:
                recovery_action = await tokendance.record_recovery(
                    session, bot.user_id, model, error_text
                )
                error_text = f"TokenDance[{recovery_action or 'error'}]: {error_text}"[:300]
                if recovery_action:
                    result_kind = "fallback"
                    result_payload = tokendance.recovery_message(
                        recovery_action, model_id=model.code
                    )
            ai_credits.log_usage(
                session,
                user_id=bot.user_id,
                bot_id=bot.id,
                event_id=msg.event_id,
                scene=msg.scene,
                model_code=model.code,
                tokens_in=0,
                tokens_out=0,
                cost_tokens=0,
                latency_ms=latency,
                ok=False,
                error=error_text[:300],
                asker=msg.user_openid,
                question=content,
                streamed=True,
                **_kb_log_fields(knowledge),
            )
            yield (result_kind, result_payload)
            return

    raw_text = "".join(collected).strip()
    if not raw_text:
        yield ("error", "上游没有返回任何内容")
        return

    if buffer_handoff:
        cleaned_ai, need_handoff, handoff_reason = ai_handoff.should_handoff_ai(handoff_cfg, raw_text)
        if need_handoff:
            handoff_reply = await ai_handoff.trigger_handoff(
                session, bot, msg, handoff_cfg,
                question=content, draft=cleaned_ai, reason=handoff_reason,
            )
            await ai_knowledge_gaps.record_handoff(
                session,
                user_id=bot.user_id,
                bot_id=bot.id,
                question=content,
                source_reason="handoff_ai",
                kb_mode=getattr(knowledge, "mode", "off") or "off",
            )
            latency_h = int((time.perf_counter() - started) * 1000)
            if is_tokendance:
                await tokendance.mark_success(session, bot.user_id)
            ai_credits.log_usage(
                session,
                user_id=bot.user_id,
                bot_id=bot.id,
                event_id=msg.event_id,
                scene=msg.scene,
                model_code=model.code,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                cost_tokens=0,
                latency_ms=latency_h,
                ok=True,
                error=None,
                asker=msg.user_openid,
                question=content,
                answer=handoff_reply,
                streamed=True,
                **_kb_log_fields(knowledge),
            )
            _remember(key, content, handoff_reply, turns)
            yield ("fallback", handoff_reply)
            return
        raw_text = cleaned_ai
        # 为保证标记判断准确，开启人工接管的机器人会缓冲完整回答后再一次性发出
        yield ("delta", raw_text)

    # 收尾统一处理替换类词：中途只判 block，替换放最后一片（replace 模式会覆盖前面的原样）
    scanned, risk_level, risk_reason = scan(raw_text, filters)
    citations: list[dict] = []
    citation_on = _citation_output_enabled(cfg)
    if risk_level == "blocked":
        final_text = (cfg.blocked_text or BLOCKED_FALLBACK).strip()
        remember_text = ""
    else:
        # 替换过的内容照样发，但末尾说明一句（不然用户以为模型自己抽风）
        base_text = scanned + WARN_TAIL if risk_level == "warn" else scanned
        final_text, citations = _attach_answer_sources(
            base_text, knowledge, enabled=citation_on
        )
        if citation_on:
            remember_text = scanned
        else:
            from app.services import knowledge_rag

            remember_text = knowledge_rag.strip_source_markers(scanned)

    latency = int((time.perf_counter() - started) * 1000)
    weight = int(model.output_weight or 3)
    cost = max(1, tokens_in + tokens_out * weight)

    if is_tokendance:
        # 用户自己的 TokenDance 账户已为本次实际 tokens 付费，不再扣 QBot AI 额度
        consumed = True
        await tokendance.mark_success(session, bot.user_id)
        charged_cost = 0
    else:
        consumed, _remaining = await ai_credits.try_consume(
            session,
            bot.user_id,
            cost,
            description=f"机器人「{bot.remark or bot.bot_name or bot.id}」流式调用 {model.name}",
        )
        charged_cost = cost if consumed else 0

    ai_credits.log_usage(
        session,
        user_id=bot.user_id,
        bot_id=bot.id,
        event_id=msg.event_id,
        scene=msg.scene,
        model_code=model.code,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        cost_tokens=charged_cost,
        latency_ms=latency,
        ok=consumed,
        error=None if consumed else "额度不足，未扣费",
        asker=msg.user_openid,
        question=content,
        answer=final_text,
        risk_level=risk_level,
        risk_reason=risk_reason,
        streamed=True,
        **_kb_log_fields(knowledge, citations),
    )

    if not consumed:
        yield ("fallback", "AI 助手的额度刚刚用完，需要机主充值后才能继续使用。")
        return

    if cache_key and not prior_history and risk_level == "none" and knowledge.hit:
        _answer_cache_put(
            cache_key,
            _CachedAnswer(
                final_text=final_text,
                memory_text=remember_text,
                citations=[dict(c) for c in citations],
                kb_mode=knowledge.mode,
                kb_hit=True,
                kb_chunks=knowledge.chunks,
            ),
        )
    _remember(key, content, remember_text, turns)
    yield ("done", (tokens_in, tokens_out, final_text))


async def stream_preview(session: AsyncSession, bot: Any, text: str):
    """试跑流式版：真调上游，不扣 QBot AI 额度、不写上下文；TokenDance 模式计入用户账户用量。"""
    cfg = await load_config(session, bot.id)
    if cfg is None:
        yield ("error", "这台机器人还没配置 AI 对话")
        return

    handoff_cfg = await ai_handoff.load_config(session, bot.id)
    query = (text or "").strip()
    handoff_keyword = ai_handoff.match_keyword(handoff_cfg, query)
    if handoff_keyword and ai_handoff.config_has_channel(handoff_cfg):
        from app.services.knowledge_rag import KnowledgeContext

        reply = ai_handoff.reply_text_of(handoff_cfg)
        yield ("delta", reply)
        yield (
            "meta",
            {
                "citations": [],
                "provider": "tokendance",
                "handoff_required": True,
                "handoff_reason": "keyword",
                "handoff_keyword": handoff_keyword,
                "handoff_draft": "",
                **KnowledgeContext().meta(),
            },
        )
        yield ("done", (0, 0, reply))
        return

    try:
        model = await _resolve_chat_model(session, bot, cfg)
    except tokendance.TokenDanceError as exc:
        yield ("error", str(exc))
        return
    if model is None:
        yield ("error", "平台上没有启用的模型")
        return
    is_tokendance = tokendance.is_tokendance_model(model)

    system_prompt, knowledge = await build_system_prompt(session, cfg, query, handoff=handoff_cfg)
    messages = [
        {"role": "system", "content": system_prompt},
        {
            "role": "user",
            "content": query[: int(cfg.max_input_chars or 500)],
        },
    ]
    buffer_handoff = bool(
        handoff_cfg is not None
        and handoff_cfg.enabled
        and handoff_cfg.ai_detect_enabled
        and ai_handoff.config_has_channel(handoff_cfg)
    )
    collected: list[str] = []
    async for event in stream_complete(model, messages, cfg):
        kind, data = event
        if kind == "delta":
            if buffer_handoff:
                collected.append(str(data))
            else:
                yield event
        elif kind == "error":
            error_text = str(data)
            if is_tokendance:
                action = await tokendance.record_recovery(
                    session, bot.user_id, model, error_text, commit=True
                )
                if action:
                    error_text = tokendance.recovery_message(action, model_id=model.code)
            yield ("error", error_text)
            return
        else:  # done
            if is_tokendance:
                await tokendance.mark_success(session, bot.user_id)
                await session.commit()
            tokens_in, tokens_out, raw_text = data
            handoff_required = False
            handoff_reason = ""
            handoff_draft = ""
            if buffer_handoff:
                # done 里的 raw_text 已含完整内容；collected 仅用于兜底
                raw_text = str(raw_text).strip() or "".join(collected).strip()
                cleaned_ai, need_handoff, handoff_reason = ai_handoff.should_handoff_ai(
                    handoff_cfg, str(raw_text)
                )
                if need_handoff:
                    handoff_required = True
                    handoff_draft = cleaned_ai[:1200]
                    final_text = ai_handoff.reply_text_of(handoff_cfg)
                    citations: list[dict] = []
                else:
                    final_text, citations = _attach_answer_sources(
                        cleaned_ai,
                        knowledge,
                        enabled=_citation_output_enabled(cfg),
                    )
                yield ("delta", final_text)
            else:
                final_text, citations = _attach_answer_sources(
                    str(raw_text).strip(),
                    knowledge,
                    enabled=_citation_output_enabled(cfg),
                )
            # 先推 meta（结构化来源快照），再推 done（最终全文；开启引用时含来源脚注）。
            # 旧消费端只识别 delta/done/error 时会忽略 meta，不影响兼容。
            yield (
                "meta",
                {
                    "citations": citations,
                    "provider": "tokendance" if is_tokendance else "platform",
                    "handoff_required": handoff_required,
                    "handoff_reason": handoff_reason,
                    "handoff_keyword": "",
                    "handoff_draft": handoff_draft,
                    **knowledge.meta(),
                },
            )
            yield ("done", (tokens_in, tokens_out, final_text))

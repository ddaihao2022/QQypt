"""支付渠道回调（无需登录，靠签名自证）。

易支付（epay V1）的要求很朴素：

- 异步通知 ``notify_url``：对方 **GET 或 POST**，参数在 query / form 里；
  平台验签通过、金额一致、订单状态推进后，**必须在响应体里原样回 `success`**
  （有些站接受 `SUCCESS`，这里统一小写 `success`），否则对方会一直重推。
- 同步跳转 ``return_url``：用户付完款浏览器被带回这里，只是给人看的页面，
  不能作为「已支付」的依据——真相以异步通知为准。

所以这里：

1. 先验签（复用 ``payments.yipay_verify``），签名不对直接 400，绝不推进订单；
2. 金额必须与订单的 ``final_amount`` 一致（防止篡改 money 参数）；
3. **幂等**：订单已不是 pending 就直接回 success，不重复交付；
4. 交付复用 ``billing._mark_paid_and_fulfill``，与人工确认走完全相同的账务路径。
"""
from __future__ import annotations

import logging
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.payments import get_provider
from app.db.base import get_db
from app.models.billing import Order

router = APIRouter()
logger = logging.getLogger(__name__)

#: 金额比对容差（元）。易支付按分报价，两位小数足够，留一点浮点余量
_AMOUNT_EPS = 0.01


async def _collect_params(request: Request) -> dict:
    """把 query 与 form 合并；易支付两种都发过。"""
    params = dict(request.query_params)
    if request.method == "POST":
        content_type = (request.headers.get("content-type") or "").lower()
        if "form" in content_type:
            form = await request.form()
            params.update({k: str(v) for k, v in form.items()})
        else:
            # 少数站用 JSON 回调
            try:
                body = await request.json()
            except Exception:  # noqa: BLE001
                body = {}
            if isinstance(body, dict):
                params.update({k: str(v) for k, v in body.items()})
    return params


@router.api_route("/yipay/notify", methods=["GET", "POST"])
async def yipay_notify(request: Request, db: AsyncSession = Depends(get_db)):
    """易支付异步通知。成功必须回纯文本 success。"""
    from app.api.v1.endpoints.billing import _mark_paid_and_fulfill, payment_config

    params = await _collect_params(request)
    config = await payment_config(db)

    provider = get_provider("yipay")
    try:
        data = await provider.verify(params, config)
    except HTTPException as exc:
        logger.warning("易支付回调被拒：%s（参数：%s）", exc.detail, {k: v for k, v in params.items() if k != "sign"})
        raise

    order = (
        await db.execute(select(Order).where(Order.order_no == data["order_no"]))
    ).scalar_one_or_none()
    if order is None:
        logger.warning("易支付回调找不到订单：%s", data["order_no"])
        raise HTTPException(status_code=404, detail="订单不存在")

    if abs(float(order.final_amount) - float(data["amount"])) > _AMOUNT_EPS:
        logger.warning(
            "易支付回调金额不符：订单 %s 应付 %s，回调 %s",
            order.order_no,
            order.final_amount,
            data["amount"],
        )
        raise HTTPException(status_code=400, detail="金额与订单不一致")

    if order.status != "pending":
        # 已处理过（或已取消）：幂等回 success，避免对方无限重推
        logger.info("易支付重复回调，订单 %s 状态 %s，直接回应", order.order_no, order.status)
        return PlainTextResponse("success")

    order.provider = "yipay"
    order.note = f"易支付回调 trade_no={data.get('trade_no') or '-'}"
    try:
        result = await _mark_paid_and_fulfill(db, order)
        await db.commit()
        logger.info("易支付支付成功：%s -> %s", order.order_no, result)
        # 提交之后再发「到账」邮件：回滚了就不会误发，也不拖慢回调响应
        from app.api.v1.endpoints.billing import schedule_paid_mail

        await schedule_paid_mail(db, order)
    except HTTPException:
        await db.rollback()
        raise
    except Exception as exc:  # noqa: BLE001
        await db.rollback()
        logger.exception("易支付交付失败：%s", exc)
        raise

    return PlainTextResponse("success")


@router.api_route("/yipay/return", methods=["GET", "POST"])
async def yipay_return(request: Request):
    """用户付完款被带回的页面：只做跳转，不改订单状态。"""
    params = dict(request.query_params)
    order_no = params.get("out_trade_no") or ""

    base = (settings.FRONTEND_BASE_URL or settings.PUBLIC_BASE_URL).rstrip("/")
    query = urlencode({"order_no": order_no, "from": "yipay"})
    return RedirectResponse(f"{base}/wallet?{query}", status_code=302)

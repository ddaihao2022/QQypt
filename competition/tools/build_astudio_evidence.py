#!/usr/bin/env python3
"""生成《AStudio 原生执行实据｜知识盲区雷达（增量）》PDF。

第 1 页：AStudio 执行结果截图（owner 提供，只读复制，不改图）＋范围提示；
第 2 页：4 个真实 Git Commit、独立验证数字与仍建议导出的原始轨迹说明。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image, ImageDraw  # noqa: E402

from build_visuals import (  # noqa: E402
    BLUE, CYAN, LIME, GOLD, INK, LINE, MUTED, PAPER, WHITE,
    base_dark, base_light, center_text, draw_wrapped, font, make_logo, pill, rgb,
    shadow_card, wrap_lines,
)

ROOT = Path(__file__).resolve().parents[1]
EVID = ROOT / "astudio-evidence"
W, H = 1240, 1754
MX = 88


def header(d, kicker: str, title: str, subtitle: str):
    d.text((MX, 52), kicker, font=font("medium", 23), fill=rgb(BLUE))
    d.text((MX, 92), title, font=font("bold", 48), fill=rgb(INK))
    d.text((MX, 166), subtitle, font=font("regular", 25), fill=rgb(MUTED))
    d.line((MX, 214, W - MX, 214), fill=rgb("#D8E3F4"), width=2)


def footer(d, page: int):
    d.line((MX, H - 54, W - MX, H - 54), fill=rgb("#D8E3F4"), width=1)
    d.text((MX, H - 43), "知擎智服 KnoPilot  /  AStudio 原生执行实据·增量  /  2026-12-19", font=font("regular", 18), fill=rgb("#7B8EA8"))
    d.text((W - MX - 58, H - 43), f"{page} / 2", font=font("medium", 18), fill=rgb("#7B8EA8"))


def page1() -> Image.Image:
    img = base_light(W, H)
    d = ImageDraw.Draw(img)
    # dark header band
    band = base_dark(W, 225, "#061225", "#0B2550", "#0F3A70")
    mask = Image.new("L", (W, 225), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle((0, -30, W, 255), radius=40, fill=255)
    img.paste(band, (0, 0), mask)
    img = img.convert("RGBA")
    logo = make_logo(112, tile=True)
    img.alpha_composite(logo, (MX, 52))
    d = ImageDraw.Draw(img)
    d.text((MX + 134, 48), "AStudio 原生执行实据", font=font("bold", 48), fill=rgb(WHITE))
    d.text((MX + 138, 116), "知识盲区雷达 MVP（增量功能）", font=font("medium", 30), fill=rgb("#B8EFFF"))
    d.text((W - MX - d.textlength("2026-12-19 20:01–20:19", font=font("medium", 23)), 66), "2026-12-19 20:01–20:19", font=font("medium", 23), fill=rgb(LIME))
    d.text((W - MX - d.textlength("QBot · feature/knowledge-gaps", font=font("regular", 21)), 108), "QBot · feature/knowledge-gaps", font=font("regular", 21), fill=rgb("#C6D9F7"))

    # screenshot with rounded corners + shadow
    shot = Image.open(EVID / "01-AStudio执行结果-知识盲区雷达.png").convert("RGB")
    sw = 610
    sh = round(shot.height * sw / shot.width)
    shot = shot.resize((sw, sh), Image.LANCZOS)
    sx, sy = 96, 250
    shadow_card(img, (sx - 8, sy - 8, sx + sw + 8, sy + sh + 8), 20, fill="#FFFFFF", outline="#D9E3F2", width=2, shadow_alpha=38, blur=22, offset=(0, 10))
    # rounded screenshot mask
    m = Image.new("L", (sw, sh), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, sw - 1, sh - 1), radius=14, fill=255)
    img.paste(shot, (sx, sy), m)
    d = ImageDraw.Draw(img)

    # right-side note cards
    rx = 754
    rw = W - MX - rx
    notes = [
        ("执行主体", "AStudio", "QBot feature/knowledge-gaps\n知识盲区雷达 MVP\n执行时长 22m14s", LIME, "#0B2550"),
        ("真实提交", "4 个 Commit", "3d9c72b · 269bd26\n4631c27 · 29c8033\n13 文件 +1496 / -2", "#55E4FF", "#0E2B4D"),
        ("独立验证", "863 项通过", "后端 17 脚本全量回归\n知识盲区专项 24/24\n前端 53 页渲染通过", "#FFFFFF", "#123A68"),
    ]
    yy = 282
    for label, big, desc, accent, bg in notes:
        bh = 218
        shadow_card(img, (rx, yy, rx + rw, yy + bh), 24, fill=bg, outline="#2D5787", width=2, shadow_alpha=55, blur=20, offset=(0, 9))
        d = ImageDraw.Draw(img)
        d.text((rx + 24, yy + 22), label, font=font("medium", 21), fill=rgb(accent if accent != "#FFFFFF" else "#A7E9FF"))
        d.text((rx + 24, yy + 58), big, font=font("bold", 40), fill=rgb(accent))
        draw_wrapped(d, desc, rx + 24, yy + 116, font("regular", 21), "#D2E2F7", rw - 48, line_height=31)
        yy += bh + 20

    # caption under screenshot + scope strip
    d.text((sx, sy + sh + 10), "↑ AStudio 会话界面原始截图（由项目 owner 提供）：任务、4 个提交、实现要点与测试结果。", font=font("regular", 18), fill=rgb("#5A687C"))
    # bottom note card
    ny = 1584
    shadow_card(img, (MX, ny, W - MX, H - 78), 22, fill="#FFF8E8", outline="#EAD7A8", width=2, shadow_alpha=22, blur=14, offset=(0, 6))
    d = ImageDraw.Draw(img)
    d.text((MX + 24, ny + 17), "范围声明", font=font("bold", 22), fill=rgb("#8A5A08"))
    draw_wrapped(d, "本实据仅证明「知识盲区雷达」这一增量功能由 AStudio 产出，不追认此前平台核心代码为 AStudio 原生开发；本次界面未显示模型名，不声称为 Spark-X2.6。", MX + 130, ny + 17, font("regular", 21), "#6D5426", W - 2 * MX - 154, line_height=32, max_lines=2)
    footer(d, 1)
    return img.convert("RGB")


def page2() -> Image.Image:
    img = base_light(W, H)
    d = ImageDraw.Draw(img)
    header(d, "EVIDENCE SUMMARY  /  提交与验证", "不是口头声称：可复跑的增量和真实提交", "基线 243f6e7；4 个 commit 均可在 Git 历史中核对；独立验证由 Lead 在合并后复跑")
    d.text((MX, 244), "01  AStudio 提交记录（实际 Git · +0800）", font=font("bold", 29), fill=rgb(INK))
    commits = [
        ("3d9c72b", "20:01:07", "feat(ai): 新增知识盲区数据表 ai_knowledge_gaps 与迁移"),
        ("269bd26", "20:06:22", "feat(ai): 知识盲区服务、记录接入与查询接口"),
        ("4631c27", "20:12:48", "test(ai): 补充知识盲区雷达后端测试并修正聚合 case 写法"),
        ("29c8033", "20:18:46", "feat(frontend): 新增知识盲区雷达页面与导航入口"),
    ]
    ty = 300
    for i, (sha, tm, msg) in enumerate(commits):
        yy = ty + i * 100
        shadow_card(img, (MX, yy, W - MX, yy + 86), 20, fill=WHITE, outline=LINE, width=2, shadow_alpha=22, blur=14, offset=(0, 6))
        d = ImageDraw.Draw(img)
        pill(d, MX + 18, yy + 16, sha, font("medium", 23), fill=(20, 107, 255, 235), text_fill=WHITE, padx=18, pady=9)
        d.text((MX + 184, yy + 11), f"2026-12-19 {tm}", font=font("medium", 19), fill=rgb("#536178"))
        draw_wrapped(d, msg, MX + 184, yy + 39, font("medium", 22), INK, W - 2 * MX - 208, line_height=30, max_lines=1)
        # fit long commit msg might exceed; shrink if needed
    # 02 validation card
    vy = 728
    shadow_card(img, (MX, vy, W - MX, vy + 415), 26, fill="#091C38", outline="#244B7E", width=2, shadow_alpha=55, blur=26, offset=(0, 14))
    d = ImageDraw.Draw(img)
    d.text((MX + 28, vy + 22), "02  独立验证结果", font=font("bold", 29), fill=rgb(LIME))
    validations = [
        ("知识盲区专项", "24 / 24 通过", "miss / handoff 记录、去重、聚合、状态、归属、流式接入"),
        ("合并后后端全量回归", "863 项全过", "17 个脚本含流式 7 项；接管 47、RAG 78 等"),
        ("前端构建与渲染", "53 页全过", "npm run build 与 53 页渲染检查全部通过"),
        ("生产部署验证", "healthy", "生产镜像 ea0701d…；新资源已上线；错误日志 0"),
    ]
    yy = vy + 82
    for label, value, desc in validations:
        d.text((MX + 30, yy), label, font=font("medium", 23), fill=rgb("#AFC8E8"))
        d.text((MX + 285, yy - 2), value, font=font("bold", 27), fill=rgb(WHITE))
        draw_wrapped(d, desc, MX + 490, yy, font("regular", 19), "#AFC8E8", W - 2 * MX - 518, line_height=26, max_lines=2)
        yy += 78

    # 03 scope / to attach
    sy = 1180
    shadow_card(img, (MX, sy, W - MX, sy + 360), 26, fill=WHITE, outline=LINE, width=2, shadow_alpha=24, blur=18, offset=(0, 8))
    d = ImageDraw.Draw(img)
    d.text((MX + 28, sy + 22), "03  证据范围与仍需补充", font=font("bold", 29), fill=rgb(INK))
    points = [
        "已具备：AStudio 执行结果截图、4 个真实 Git 提交与代码 diff、独立复跑测试与生产部署核验。",
        "范围：只覆盖增量「知识盲区雷达」；此前 QBot 平台、RAG、TokenDance、人工接管由 DeepSeek Harness 开发，不扩大表述。",
        "如平台支持：请从 AStudio 导出完整 /init 记录、会话轨迹/任务 ID（以及实际使用的模型信息）放入 raw/；若无法导出，先向主办方确认本实据是否可接受。",
        "一页案例卡：另附《知擎智服-一页案例卡.pdf》（A4 单页）。详细记录见 competition/astudio-evidence/AStudio原生执行实据-知识盲区雷达.md。",
    ]
    yy = sy + 78
    for text in points:
        d.ellipse((MX + 34, yy + 10, MX + 46, yy + 22), fill=rgb(BLUE))
        yy, _ = draw_wrapped(d, text, MX + 62, yy, font("regular", 23), "#3D4B61", W - 2 * MX - 94, line_height=35)
        yy += 10
    footer(d, 2)
    return img.convert("RGB")


def main():
    p1 = page1()
    p2 = page2()
    out = ROOT / "知擎智服-AStudio执行实据-知识盲区雷达.pdf"
    p1.save(out, "PDF", resolution=150.0, save_all=True, append_images=[p2], quality=92, subsampling=0)
    (EVID / "evidence-page1.jpg").write_bytes(b"")
    (EVID / "evidence-page1.jpg").unlink(missing_ok=True)
    p1.save(EVID / "evidence-page1.jpg", quality=88)
    p2.save(EVID / "evidence-page2.jpg", quality=88)
    print(out.relative_to(ROOT), f"{out.stat().st_size / 1024 / 1024:.2f} MiB")


if __name__ == "__main__":
    main()

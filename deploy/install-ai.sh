#!/usr/bin/env bash
# 生产环境安装「内置 AI 对话」
# 用法：sed -i 's/\r$//' /tmp/install-ai.sh && bash /tmp/install-ai.sh
set -euo pipefail

cd /srv/qqbot
COMPOSE="sudo docker compose -f docker-compose.yml -f docker-compose.prod.yml"

echo "=================================================="
echo "[1/7] 解压后端代码"
echo "=================================================="
sudo tar -xzf /tmp/ai-backend.tgz -C backend/
ls backend/app/models/ai_chat.py >/dev/null && echo "  ✓ ai_chat.py 已就位"

echo
echo "=================================================="
echo "[2/7] 注入 compose 环境变量"
echo "=================================================="
if grep -q 'AI_UPSTREAM_BASE_URL' docker-compose.yml; then
  echo "  → 已存在，跳过"
else
  cat > /tmp/ai-env-block.txt <<'BLOCK'
      # 内置 AI 对话（易发云，1:1 充值；$1/1M 输入、$4/1M 输出）
      AI_UPSTREAM_BASE_URL: ${AI_UPSTREAM_BASE_URL:-https://ai.38yun.cn/v1}
      AI_UPSTREAM_API_KEY: ${AI_UPSTREAM_API_KEY:-}
      AI_UPSTREAM_MODEL: ${AI_UPSTREAM_MODEL:-deepseek-v4.1-flash}
      AI_OUTPUT_WEIGHT: ${AI_OUTPUT_WEIGHT:-3}
      AI_TIMEOUT_SECONDS: ${AI_TIMEOUT_SECONDS:-60}
BLOCK
  LINE=$(grep -n 'AUTH_STRICT: "true"' docker-compose.yml | head -1 | cut -d: -f1)
  if [ -z "$LINE" ]; then
    echo "  ✗ 找不到 AUTH_STRICT 锚点，中止（docker-compose.yml 未改动）"
    exit 1
  fi
  sudo sed -i "${LINE}r /tmp/ai-env-block.txt" docker-compose.yml
  echo "  ✓ 已插入到第 ${LINE} 行之后"
fi

echo
echo "=================================================="
echo "[3/7] 写入 .env"
echo "=================================================="
if grep -q '^AI_UPSTREAM_API_KEY=' .env; then
  echo "  → .env 已有 AI 配置，跳过"
else
  sudo tee -a .env >/dev/null <<'ENVBLOCK'

# ---- 内置 AI 对话（易发云）----
AI_UPSTREAM_BASE_URL=https://ai.38yun.cn/v1
AI_UPSTREAM_API_KEY=sk-xB5ZzsfT66wJ20CR7ISmB1sccnsbDkSLWuNVgyAQBXSRMjXz
AI_UPSTREAM_MODEL=deepseek-v4.1-flash
AI_OUTPUT_WEIGHT=3
AI_TIMEOUT_SECONDS=60
ENVBLOCK
  echo "  ✓ 已写入 .env"
fi

echo
echo "=================================================="
echo "[4/7] 校验 compose 配置"
echo "=================================================="
$COMPOSE config >/dev/null && echo "  ✓ YAML 合法"
echo "  AI 相关环境变量："
$COMPOSE config | grep -E 'AI_UPSTREAM|AI_OUTPUT|AI_TIMEOUT' | sed 's/^/    /'

echo
echo "=================================================="
echo "[5/7] 重建并启动 backend（约 1-3 分钟）"
echo "=================================================="
$COMPOSE up -d --build backend
echo "  等待就绪..."
for i in $(seq 1 30); do
  if curl -sf http://127.0.0.1:8010/health >/dev/null 2>&1 || curl -sf http://127.0.0.1:8010/api/openapi.json >/dev/null 2>&1; then
    echo "  ✓ 已就绪（${i}0 秒内）"
    break
  fi
  sleep 3
done
$COMPOSE ps backend

echo
echo "=================================================="
echo "[6/7] 建表 + 写入模型与额度包"
echo "=================================================="
$COMPOSE exec -T backend python tools/seed_ai.py --apply

echo
echo "=================================================="
echo "[7/7] 替换前端静态文件"
echo "=================================================="
if [ -f /tmp/ai-web.tgz ]; then
  sudo rm -rf web.prev
  sudo mv web web.prev
  sudo mkdir -p web
  sudo tar -xzf /tmp/ai-web.tgz -C web --strip-components=1
  sudo chown -R www-data:www-data web
  echo "  ✓ web 已替换（旧版在 web.prev）"
else
  echo "  → 没有 /tmp/ai-web.tgz，跳过"
fi

echo
echo "=================================================="
echo "完成。当前 AI 状态："
echo "=================================================="
$COMPOSE exec -T backend python tools/inspect_ai.py

FROM python:3.12-slim

WORKDIR /app

# 插件子进程可能要用到的编译工具；先装后清，控制镜像体积
RUN apt-get update && apt-get install -y --no-install-recommends \
        gcc \
        g++ \
        libffi-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
# 国内机器连 PyPI 慢时，构建加 --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ARG PIP_INDEX_URL=https://pypi.org/simple
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -i ${PIP_INDEX_URL} -r requirements.txt

COPY . .

# 运行时目录：数据库与插件都放这里，部署时挂载出去
RUN mkdir -p /app/data /app/plugins

ENV PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    PLUGIN_DIR=/app/plugins

EXPOSE 8000

# 用应用自身的根路由做健康检查，避免额外装 curl
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/').status==200 else 1)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]

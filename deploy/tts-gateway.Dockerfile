# 朗读网关容器镜像（配合 deploy/tts-gateway.py）
#   docker build -f deploy/tts-gateway.Dockerfile -t tts-gateway:local .
# NAS 上另有一种放法：把本文件拷到网关目录、脚本改名 server.py 后直接 build
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TTS_PORT=9912

# 只装 edge-tts 一个依赖（自带 aiohttp 与证书校验）
RUN pip install --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple edge-tts==7.4.1

# 网关把运行期配置写在 ~/.local/share（密钥/端点），首启要能落盘；
# 目录不存在时 load_config 直接抛 FileNotFoundError，容器会反复重启
RUN mkdir -p /root/.local/share

WORKDIR /app
COPY tts-gateway.py /app/server.py

EXPOSE 9912

HEALTHCHECK --interval=30s --timeout=6s --start-period=8s --retries=3 \
  CMD python3 -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:9912/health',timeout=4)" || exit 1

CMD ["python3", "-u", "/app/server.py"]

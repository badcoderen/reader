# 朗读网关容器镜像（配合 deploy/tts-gateway.py）
#   docker build -f deploy/tts-gateway.Dockerfile -t tts-gateway:local .
# 模型不进镜像（156MB 模型 + 52MB 音色库，更新一次就得重推镜像），
# 运行时挂到 /models：
#   -v /path/to/models:/models:ro
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TTS_PORT=9912 \
    KOKORO_ONNX_DIR=/models

# edge-tts       免费云端神经音，不受本地算力限制，作为兜底
# kokoro-onnx    本地 ONNX 中文合成，82M 模型，CPU 即可（8 核实测 RTF 0.24）
# misaki[zh]     中文 G2P：jieba 分词 + 多音字 + 数字转读 + 注音合体
# espeakng-loader 中英混排时把英文转音素；pip 包自带 espeak-ng 与音库，
#                 不用 apt 装系统包（内网构建更稳）
# 版本写死：这套组合实测可用，别让依赖漂移
RUN pip install --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple \
      edge-tts==7.4.1 \
      kokoro-onnx==0.6.1 \
      "misaki[zh]==0.9.4" \
      espeakng-loader==0.2.4 \
      soundfile

# 网关把运行期配置写在 ~/.local/share（密钥/端点），首启要能落盘；
# 目录不存在时 load_config 直接抛 FileNotFoundError，容器会反复重启
RUN mkdir -p /root/.local/share /models

WORKDIR /app
COPY tts-gateway.py /app/server.py

EXPOSE 9912

HEALTHCHECK --interval=30s --timeout=6s --start-period=20s --retries=3 \
  CMD python3 -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:9912/health',timeout=4)" || exit 1

CMD ["python3", "-u", "/app/server.py"]

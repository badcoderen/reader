#!/usr/bin/env python3
"""多引擎 TTS 网关 v3 (hub 托管, 端口 9912): 引擎/密钥/端点全部运行时可配置.

配置不再依赖 env: 前端「TTS 引擎」区块 per-引擎「配置」按钮 → POST /config 落盘
(网关主机 ~/.local/share/tts-gateway-config.json, 0600); env 仅作首次种子值.
密钥只留网关主机, GET /config 只回掩码值.

端点:
  GET  /health
  GET  /engines            → {gpu, auto, engines:[{id,name,kind,available,reason,gpu,rtf?,setup}]}
  GET  /voices?engine=<id> → [{id,name,gender?}]
  GET  /tts?text=&voice=&engine=<id|auto>&rate=<倍率> → 音频字节 (rate 在 edge/kokoro 合成端生效, 缺省 1.0)
  GET  /config             → 掩码配置视图 {sections:{...masked}, endpoints:{...}}
  POST /config             → body {section:{field:str}} 合并落盘 (空串=清除), 回掩码视图
  POST /test               → body {engine, voice?} 真实合成一段, 回 {ok, ms, error?}

auto 优先级: 自建 (kokoro→cosyvoice→gptsovits, kokoro-onnx 实测 RTF≤1.2 才入)
  → edge (免费云) → tencent → aliyun → volc → generic.
"""
import asyncio
import base64
import datetime
import hashlib
import hmac
import io
import json
import os
import shutil
import subprocess
import time
import uuid
import wave
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import BoundedSemaphore, Lock, Thread
from urllib.parse import urlparse, parse_qs, quote

PORT = 9912
CONFIG_PATH = os.environ.get(
    "TTS_GATEWAY_CONFIG", os.path.expanduser("~/.local/share/tts-gateway-config.json"))
RTF_AUTO_LIMIT = 1.2

DEFAULT_CONFIG: dict = {
    "tencent": {"secret_id": "", "secret_key": ""},
    "aliyun": {"access_key_id": "", "access_key_secret": ""},
    "volc": {"app_id": "", "token": "", "cluster": "volcengine_streaming_common"},
    "endpoints": {
        "kokoro_onnx_dir": os.path.expanduser("~/.local/share/tts-models"),
        "kokoro_url": "http://127.0.0.1:8880",
        "cosyvoice_url": "http://127.0.0.1:9880",
        "gptsovits_url": "http://127.0.0.1:9881",
    },
    "generic_template": "",
}

# env 种子 (首次无配置文件时向后兼容)
_ENV_SEED = {
    "tencent": {"secret_id": os.environ.get("TENCENT_SECRET_ID", ""),
                "secret_key": os.environ.get("TENCENT_SECRET_KEY", "")},
    "aliyun": {"access_key_id": os.environ.get("ALIYUN_ACCESS_KEY_ID", ""),
               "access_key_secret": os.environ.get("ALIYUN_ACCESS_KEY_SECRET", "")},
    "endpoints": {
        "kokoro_onnx_dir": os.environ.get("KOKORO_ONNX_DIR", ""),
        "kokoro_url": os.environ.get("KOKORO_URL", ""),
        "cosyvoice_url": os.environ.get("COSYVOICE_URL", ""),
        "gptsovits_url": os.environ.get("GPT_SOVITS_URL", ""),
    },
    "generic_template": os.environ.get("GENERIC_TTS_TEMPLATE", ""),
}

CFG: dict = json.loads(json.dumps(DEFAULT_CONFIG))


def load_config() -> None:
    global CFG
    CFG = json.loads(json.dumps(DEFAULT_CONFIG))
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, encoding="utf-8") as fh:
                saved = json.load(fh)
            for section, fields in saved.items():
                if isinstance(fields, dict) and section in CFG:
                    for key, val in fields.items():
                        if key in CFG[section]:
                            CFG[section][key] = val
                elif section in CFG and isinstance(fields, str):
                    CFG[section] = fields
        except Exception:  # noqa: BLE001 - 坏配置回退默认
            pass
    else:  # env 种子
        for section, fields in _ENV_SEED.items():
            if isinstance(fields, dict):
                for key, val in fields.items():
                    if val and key in CFG.get(section, {}):
                        CFG[section][key] = val
            elif fields:
                CFG[section] = fields
        save_config()


def save_config() -> None:
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(CFG, fh, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, CONFIG_PATH)


SECRET_FIELDS = {("tencent", "secret_key"), ("aliyun", "access_key_secret"), ("volc", "token")}


def mask(value: str) -> str:
    if not value:
        return ""
    return value[:4] + "****" + value[-4:] if len(value) > 10 else "****"


def masked_config() -> dict:
    out: dict = {"sections": {}, "endpoints": dict(CFG["endpoints"]),
                 "generic_template": CFG["generic_template"]}
    for section in ("tencent", "aliyun", "volc"):
        out["sections"][section] = {
            key: (mask(val) if (section, key) in SECRET_FIELDS else val)
            for key, val in CFG[section].items()
        }
    return out


def apply_config(patch: dict) -> None:
    for section, fields in patch.items():
        if not isinstance(fields, dict):
            if section == "generic_template" and isinstance(fields, str):
                CFG["generic_template"] = fields
            continue
        if section not in CFG or not isinstance(CFG[section], dict):
            continue
        for key, val in fields.items():
            if key in CFG[section] and isinstance(val, str):
                CFG[section][key] = val
    save_config()


_gpu_cache: bool | None = None
_edge_import_ok: bool | None = None
_kokoro_inst = None
_kokoro_g2p = None
_kokoro_lock = Lock()
# ONNX 推理吃满 CPU, 而且每路请求都有独立张量: 多设备同时朗读(手机+平板+电脑)
# 不设上限会把 8 核和内存一起打满。超出的请求排队, 前端本来就有预取, 感知不到。
_kokoro_slots = BoundedSemaphore(int(os.environ.get("KOKORO_CONCURRENCY", "3")))
_rtf_cache: dict[str, float] = {}
_aliyun_token: dict[str, float | str] = {"id": "", "expire": 0.0}


def has_gpu() -> bool:
    global _gpu_cache
    if _gpu_cache is None:
        _gpu_cache = shutil.which("nvidia-smi") is not None and subprocess.run(
            ["nvidia-smi", "-L"], capture_output=True).returncode == 0
    return _gpu_cache


def http_probe(url: str, timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.status < 500
    except Exception:  # noqa: BLE001
        return False


def post_json(url: str, payload: dict, timeout: float = 120, headers: dict | None = None) -> bytes:
    hdr = {"Content-Type": "application/json"}
    if headers:
        hdr.update(headers)
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=hdr)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


# ---------- 引擎实现: 统一返回 (音频字节, content-type) ----------

# v1.1-zh 才是中文模型；v1.0 只有英文，喂中文会读成噪音
KOKORO_ZH_MODELS = ("kokoro-v1.1-zh.fp16.onnx", "kokoro-v1.1-zh.onnx",
                    "kokoro-v1.1-zh.int8.onnx")
KOKORO_ZH_DEFAULT = "zf_001"


def _kokoro_paths() -> tuple[str, str, bool] | None:
    """返回 (模型路径, 音色库路径, 是否中文版)；凑不齐一套返回 None。"""
    d = CFG["endpoints"]["kokoro_onnx_dir"]
    if not d:
        return None
    voices_zh = os.path.join(d, "voices-v1.1-zh.bin")
    if os.path.exists(voices_zh):
        for name in KOKORO_ZH_MODELS:
            model = os.path.join(d, name)
            if os.path.exists(model):
                return model, voices_zh, True
    model = os.path.join(d, "kokoro-v1.0.onnx")
    voices = os.path.join(d, "voices-v1.0.bin")
    if os.path.exists(model) and os.path.exists(voices):
        return model, voices, False
    return None


def kokoro_onnx_ready() -> bool:
    return _kokoro_paths() is not None


def kokoro_instance():
    global _kokoro_inst
    if _kokoro_inst is None:
        with _kokoro_lock:
            if _kokoro_inst is None:
                from kokoro_onnx import Kokoro
                model, voices, is_zh = _kokoro_paths()
                kwargs = {}
                if is_zh:
                    # 中文版必须给词表配置，否则 token 与音素映射错位，合成出来是噪音
                    cfg = os.path.join(os.path.dirname(model), "config.json")
                    if os.path.exists(cfg):
                        kwargs["vocab_config"] = cfg
                _kokoro_inst = (Kokoro(model, voices, **kwargs), is_zh)
    return _kokoro_inst


class _EnFallback:
    """整段英文交给 espeak 音素化，输出与 Kokoro 英文词表对齐的 IPA。

    misaki 的 EspeakFallback 只认 MToken 对象，而 zh.ZHG2P 传的是裸字符串
    (它自己在 TODO 里也承认这块是脆的)，这里用最小鸭子类型把两头接起来。
    没有它时 ZHG2P 会把英文整段替换成 ❓，中英混排的词就丢了。
    """

    def __init__(self):
        from misaki import espeak
        self._fb = espeak.EspeakFallback(False)  # False = 美音

    def __call__(self, text: str) -> str:
        class _Tok:
            __slots__ = ("text",)

        tok = _Tok()
        tok.text = text
        try:
            ps, _ = self._fb(tok)
            return ps or ""
        except Exception:  # noqa: BLE001
            return ""


def kokoro_g2p():
    """中文 G2P: 字素 → 音素。夹在中文里的英文/数字由 espeak-ng 兜底。"""
    global _kokoro_g2p
    if _kokoro_g2p is None:
        with _kokoro_lock:
            if _kokoro_g2p is None:
                from misaki import zh
                en = None
                try:
                    en = _EnFallback()
                except Exception:  # noqa: BLE001  没装 espeak 就退回纯中文模式
                    pass
                _kokoro_g2p = zh.ZHG2P(version="1.1", en_callable=en)
    return _kokoro_g2p


def _kokoro_zh_name(vid: str) -> str:
    """音色库里只有 zf_001 这类编号，翻成「女声 001」至少能看出性别。"""
    if vid.startswith("zf_"):
        return f"女声 {vid[3:]}"
    if vid.startswith("zm_"):
        return f"男声 {vid[3:]}"
    return vid


def kokoro_voice_ids() -> list[str]:
    """音色库里的全部 key，用于前端下拉（避免把音色名写死写错）。"""
    paths = _kokoro_paths()
    if not paths:
        return []
    import numpy as np
    try:
        data = np.load(paths[1])
        return [str(k) for k in getattr(data, "files", [])]
    except Exception:  # noqa: BLE001
        return []


_kokoro_voices: set[str] | None = None


def kokoro_voice_set() -> set[str]:
    global _kokoro_voices
    if _kokoro_voices is None:
        _kokoro_voices = set(kokoro_voice_ids())
    return _kokoro_voices


def synth_kokoro(text: str, voice: str, rate: float = 1.0) -> tuple[bytes, str]:
    paths = _kokoro_paths()
    if paths:
        import numpy as np
        kokoro, is_zh = kokoro_instance()
        # 换引擎时前端残留的旧音色(如 edge 的 zh-CN-YunxiNeural)在本地库里不存在,
        # 直接喂进去会 KeyError → 502 → 前端白白回退系统音
        if voice not in kokoro_voice_set():
            voice = KOKORO_ZH_DEFAULT if is_zh else "af_heart"
        if is_zh:
            phonemes, _ = kokoro_g2p()(text)
            with _kokoro_slots:
                samples, sr = kokoro.create(phonemes, voice=voice, speed=rate, is_phonemes=True)
        else:
            with _kokoro_slots:
                samples, sr = kokoro.create(text, voice=voice, speed=rate)
        pcm = np.clip(samples, -1.0, 1.0)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes((pcm * 32767).astype("<i2").tobytes())
        return buf.getvalue(), "audio/wav"
    data = post_json(f"{CFG['endpoints']['kokoro_url']}/v1/audio/speech",
                     {"input": text, "voice": voice, "response_format": "mp3"})
    return data, "audio/mpeg"


def measure_kokoro_rtf() -> float:
    if "kokoro" in _rtf_cache:
        return _rtf_cache["kokoro"]
    t0 = time.monotonic()
    audio, _ = synth_kokoro(
        "少年踏出村子的那一刻，身后是整个村子的期盼，风从山那边吹来，带着草木与泥土的气息，他回头看了一眼，便再也没有回头。",
        KOKORO_ZH_DEFAULT)
    dt = time.monotonic() - t0
    # 44 字节是 WAV 头，别算进音频时长
    rtf = dt / max((len(audio) - 44) / (24000 * 2), 0.01)
    _rtf_cache["kokoro"] = rtf
    return rtf


def synth_cosyvoice(text: str, voice: str) -> tuple[bytes, str]:
    return post_json(f"{CFG['endpoints']['cosyvoice_url']}/",
                     {"text": text, "spk": voice, "stream": False}), "audio/mpeg"


def synth_gptsovits(text: str, voice: str) -> tuple[bytes, str]:
    payload = {"text": text, "text_lang": "zh", "text_split_method": "cut5"}
    if voice:
        payload.update({"ref_audio_path": voice, "prompt_lang": "zh"})
    return post_json(f"{CFG['endpoints']['gptsovits_url']}/tts", payload), "audio/mpeg"


def edge_ok() -> bool:
    global _edge_import_ok
    if _edge_import_ok is None:
        try:
            import edge_tts  # noqa: F401
            _edge_import_ok = True
        except Exception:  # noqa: BLE001
            _edge_import_ok = False
    return _edge_import_ok


def synth_edge(text: str, voice: str, rate: float = 1.0) -> tuple[bytes, str]:
    """edge-tts 合成。

    rate 是倍率 (1.0 = 原速), 转成 prosody 百分比交给合成端变速 —— 比播放端
    playbackRate 拉伸干净, 不变调也不出金属音. 微软这个免费端点偶发 503(瞬时限流),
    退避重试三次基本都能过.
    """
    import edge_tts

    percent = max(-50, min(100, int(round((rate - 1.0) * 100))))
    prosody = f"{percent:+d}%"

    async def once() -> bytes:
        chunks: list[bytes] = []
        async for c in edge_tts.Communicate(text, voice, rate=prosody).stream():
            if c["type"] == "audio":
                chunks.append(c["data"])
        return b"".join(chunks)

    async def run() -> bytes:
        last: Exception | None = None
        for attempt in range(3):
            try:
                audio = await once()
                if audio:
                    return audio
                last = RuntimeError("合成结果为空")
            except Exception as exc:  # noqa: BLE001 - 退避后重试, 最后一次抛出
                last = exc
            if attempt < 2:
                await asyncio.sleep(1.2 * (2**attempt))
        raise last if last is not None else RuntimeError("edge 合成失败")

    return asyncio.run(run()), "audio/mpeg"


def parse_rate(raw: str) -> float:
    """前端倍率字符串 → 浮点; 脏值一律当 1.0, 范围收敛到 0.5~2.0."""
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 1.0
    return max(0.5, min(2.0, value))


def _tencent_sign(payload: str, date: str, timestamp: int) -> dict:
    def hmac_sha256(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode(), hashlib.sha256).digest()

    secret = CFG["tencent"]["secret_key"]
    ident = CFG["tencent"]["secret_id"]
    algo = "TC3-HMAC-SHA256"
    ct = "application/json; charset=utf-8"
    canonical = (f"POST\n/\n\ncontent-type:{ct}\nhost:tts.tencentcloudapi.com\n\n"
                 f"content-type;host\n{hashlib.sha256(payload.encode()).hexdigest()}")
    scope = f"{date}/tts/tc3_request"
    string = f"{algo}\n{timestamp}\n{scope}\n{hashlib.sha256(canonical.encode()).hexdigest()}"
    k_date = hmac_sha256(("TC3" + secret).encode(), date)
    k_service = hmac_sha256(k_date, "tts")
    k_signing = hmac_sha256(k_service, "tc3_request")
    sig = hmac.new(k_signing, string.encode(), hashlib.sha256).hexdigest()
    return {
        "Authorization": f"{algo} Credential={ident}/{scope}, SignedHeaders=content-type;host, Signature={sig}",
        "Content-Type": ct, "Host": "tts.tencentcloudapi.com",
        "X-TC-Action": "TextToVoice", "X-TC-Version": "2019-08-23",
        "X-TC-Timestamp": str(timestamp), "X-TC-Region": "ap-guangzhou",
    }


def synth_tencent(text: str, voice: str) -> tuple[bytes, str]:
    now = datetime.datetime.now(datetime.timezone.utc)
    ts = int(now.timestamp())
    date = now.strftime("%Y-%m-%d")
    payload = json.dumps({"Text": text, "SessionId": "reader", "VoiceType": int(voice or 101001),
                          "Codec": "mp3", "Speed": 0, "Volume": 0})
    req = urllib.request.Request("https://tts.tencentcloudapi.com", data=payload.encode(),
                                 headers=_tencent_sign(payload, date, ts))
    with urllib.request.urlopen(req, timeout=60) as resp:
        body = json.loads(resp.read())
    audio = body.get("Response", {}).get("Audio")
    if not audio:
        raise RuntimeError(json.dumps(body.get("Response", {}), ensure_ascii=False)[:200])
    return base64.b64decode(audio), "audio/mpeg"


def _aliyun_rpc_url(params: dict[str, str]) -> str:
    def enc(s: str) -> str:
        return quote(s, safe="~")

    common = {
        "Format": "JSON", "Version": "2019-02-21", "AccessKeyId": CFG["aliyun"]["access_key_id"],
        "SignatureMethod": "HMAC-SHA1",
        "Timestamp": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "SignatureVersion": "1.0", "SignatureNonce": uuid.uuid4().hex,
    }
    allp = {**common, **params}
    canon = "&".join(f"{enc(k)}={enc(str(v))}" for k, v in sorted(allp.items()))
    string = f"GET&{enc('/')}&{enc(canon)}"
    sig = base64.b64encode(hmac.new((CFG["aliyun"]["access_key_secret"] + "&").encode(),
                                    string.encode(), hashlib.sha1).digest()).decode()
    return f"https://nls-meta.cn-shanghai.aliyuncs.com/?{canon}&Signature={enc(sig)}"


def aliyun_token() -> str:
    cached_id = _aliyun_token["id"]
    if cached_id and time.time() < float(_aliyun_token["expire"]) - 60:
        return str(cached_id)
    with urllib.request.urlopen(
            _aliyun_rpc_url({"Action": "CreateToken", "RegionId": "cn-shanghai"}), timeout=30) as resp:
        body = json.loads(resp.read())
    token = body.get("Token", {})
    if not token.get("Id"):
        raise RuntimeError(json.dumps(body, ensure_ascii=False)[:200])
    _aliyun_token["id"] = str(token["Id"])
    _aliyun_token["expire"] = float(token.get("ExpireTime", time.time() + 3600))
    return str(_aliyun_token["id"])


def synth_aliyun(text: str, voice: str) -> tuple[bytes, str]:
    payload = json.dumps({
        "text": text, "voice": voice or "zhiqi_emo", "format": "mp3",
        "sample_rate": 24000, "volume": 50, "speech_rate": 0, "pitch_rate": 0,
    }).encode()
    req = urllib.request.Request(
        "https://nls-gateway-cn-shanghai.aliyuncs.com/stream/v1/tts", data=payload,
        headers={"Content-Type": "application/json", "X-NLS-Token": aliyun_token()})
    with urllib.request.urlopen(req, timeout=60) as resp:
        ctype = resp.headers.get("Content-Type", "")
        data = resp.read()
    if "audio" not in ctype and "octet-stream" not in ctype:
        raise RuntimeError(data.decode(errors="replace")[:200])
    return data, "audio/mpeg"


def synth_volc(text: str, voice: str) -> tuple[bytes, str]:
    """火山引擎语音技术 v1 HTTP (appid/token/cluster, Authorization: Bearer; token)."""
    volc = CFG["volc"]
    payload = {
        "app": {"appid": volc["app_id"], "token": volc["token"], "cluster": volc["cluster"]},
        "user": {"uid": "reader-dev"},
        "audio": {"voice": voice or "BV001_streaming", "format": "mp3", "sample_rate": 24000},
        "request": {"reqid": uuid.uuid4().hex, "text": text, "operation": "query"},
    }
    data = post_json("https://openspeech.bytedance.com/api/v1/tts", payload,
                     headers={"Authorization": f"Bearer; {volc['token']}"})
    body = json.loads(data)
    audio = body.get("data")
    if not audio:
        raise RuntimeError(json.dumps(body, ensure_ascii=False)[:200])
    return base64.b64decode(audio), "audio/mpeg"


def synth_generic(text: str, voice: str) -> tuple[bytes, str]:
    template = CFG["generic_template"]
    url = template.replace("{text}", quote(text[:500])).replace("{voice}", quote(voice))
    if "{voice}" not in template:
        url += ("&" if "?" in url else "?") + "voice=" + quote(voice)
    with urllib.request.urlopen(url, timeout=60) as resp:
        return resp.read(), "audio/mpeg"


ENGINES: list[dict] = [
    {"id": "kokoro", "name": "Kokoro (自建·ONNX)", "kind": "self-hosted",
     "synth": synth_kokoro,
     "probe": lambda: kokoro_onnx_ready() or http_probe(f"{CFG['endpoints']['kokoro_url']}/v1/models"),
     "setup": "配置模型目录 (kokoro-v1.1-zh.fp16.onnx + voices-v1.1-zh.bin + config.json)；纯离线，不依赖云服务",
     "config_fields": [("endpoints.kokoro_onnx_dir", "模型目录 (含 kokoro-v1.1-zh*.onnx)"),
                       ("endpoints.kokoro_url", "Kokoro-FastAPI 端点 (无模型时代理)")],
     "voices": None},
    {"id": "cosyvoice", "name": "CosyVoice (自建·流式)", "kind": "self-hosted",
     "synth": synth_cosyvoice, "probe": lambda: http_probe(f"{CFG['endpoints']['cosyvoice_url']}/"),
     "setup": "配置 CosyVoice server 端点",
     "config_fields": [("endpoints.cosyvoice_url", "CosyVoice server 端点")],
     "voices": [("中文女", "中文·女"), ("中文男", "中文·男"), ("粤语女", "粤语·女")]},
    {"id": "gptsovits", "name": "GPT-SoVITS (自建·克隆)", "kind": "self-hosted",
     "synth": synth_gptsovits, "probe": lambda: http_probe(f"{CFG['endpoints']['gptsovits_url']}/"),
     "setup": "配置 api_v2.py 端点 (voice 传 ref_audio_path)",
     "config_fields": [("endpoints.gptsovits_url", "GPT-SoVITS api_v2 端点")],
     "voices": [("", "默认参考音")]},
    {"id": "edge", "name": "edge-tts (免费云·神经音)", "kind": "cloud-free",
     "synth": synth_edge, "probe": edge_ok, "setup": "网关内置, 无需配置",
     "config_fields": [], "voices": None},
    {"id": "tencent", "name": "腾讯云 TTS (密钥云)", "kind": "cloud-keyed",
     "synth": synth_tencent,
     "probe": lambda: bool(CFG["tencent"]["secret_id"] and CFG["tencent"]["secret_key"]),
     "setup": "控制台 CAM 取 API 密钥 + 开通语音合成, 在「配置」里填写",
     "config_fields": [("tencent.secret_id", "SecretId"), ("tencent.secret_key", "SecretKey")],
     "voices": [("101001", "智瑜·女"), ("101002", "智聆·女"), ("101003", "智美·女"),
                ("101006", "智宝龙·男"), ("101007", "智馨·女"), ("101050", "智悠·男·叙述")]},
    {"id": "aliyun", "name": "阿里云 TTS (密钥云)", "kind": "cloud-keyed",
     "synth": synth_aliyun,
     "probe": lambda: bool(CFG["aliyun"]["access_key_id"] and CFG["aliyun"]["access_key_secret"]),
     "setup": "RAM 取 AccessKey + 开通智能语音交互, 在「配置」里填写",
     "config_fields": [("aliyun.access_key_id", "AccessKeyId"),
                       ("aliyun.access_key_secret", "AccessKeySecret")],
     "voices": [("zhiqi_emo", "智琪·女·情感"), ("zhitian_emo", "智甜·女·甜"),
                ("zhichu_emo", "智初·女·清"), ("ruoxi", "若曦·女·温柔"),
                ("siyue", "思悦·女·播报"), ("zhiqian", "智倩·女·知性")]},
    {"id": "volc", "name": "火山引擎 TTS (密钥云)", "kind": "cloud-keyed",
     "synth": synth_volc,
     "probe": lambda: bool(CFG["volc"]["app_id"] and CFG["volc"]["token"]),
     "setup": "控制台语音技术取 APPID/Access Token, 在「配置」里填写",
     "config_fields": [("volc.app_id", "APPID"), ("volc.token", "Access Token"),
                       ("volc.cluster", "cluster")],
     "voices": [("BV001_streaming", "通用·女"), ("BV002_streaming", "通用·男"),
                ("BV005_streaming", "甜·女"), ("BV100_streaming", "沉·男")]},
    {"id": "generic", "name": "自定义模板 (任意 HTTP 源)", "kind": "cloud-keyed",
     "synth": synth_generic, "probe": lambda: bool(CFG["generic_template"]),
     "setup": "配置 legado 式模板 (含 {text}/{voice})",
     "config_fields": [("generic_template", "URL 模板")],
     "voices": [("", "模板内置")]},
]

DEFAULT_VOICE = {"kokoro": KOKORO_ZH_DEFAULT, "cosyvoice": "中文男", "gptsovits": "",
                 "edge": "zh-CN-YunxiNeural", "tencent": "101050", "aliyun": "zhiqi_emo",
                 "volc": "BV001_streaming", "generic": ""}

# edge 音色的中文别名: edge_tts.list_voices() 只给 ShortName + 英文 Gender,
# 中文书朗读场景下「晓晓 · 女 · 温暖」比「zh-CN-XiaoxiaoNeural · Female」直观得多。
# 没收录的音色回落原始 ShortName, 不影响可用性。
EDGE_VOICE_ALIAS = {
    "zh-CN-XiaoxiaoNeural": "晓晓 · 女 · 温暖",
    "zh-CN-XiaoyiNeural": "晓伊 · 女 · 活泼",
    "zh-CN-YunxiNeural": "云希 · 男 · 叙述（推荐）",
    "zh-CN-YunjianNeural": "云健 · 男 · 沉稳",
    "zh-CN-YunyangNeural": "云扬 · 男 · 播报",
    "zh-CN-YunxiaNeural": "云夏 · 男 · 少年",
    "zh-CN-liaoning-XiaobeiNeural": "晓北 · 女 · 东北话",
    "zh-CN-shaanxi-XiaoniNeural": "晓妮 · 女 · 陕西话",
    "zh-HK-HiuGaaiNeural": "曉佳 · 女 · 粤语",
    "zh-HK-HiuMaanNeural": "曉曼 · 女 · 粤语",
    "zh-HK-WanLungNeural": "雲龍 · 男 · 粤语",
    "zh-TW-HsiaoChenNeural": "曉臻 · 女 · 国语",
    "zh-TW-HsiaoYuNeural": "曉雨 · 女 · 国语",
    "zh-TW-YunJheNeural": "雲哲 · 男 · 国语",
}


def engine_states() -> list[dict]:
    gpu = has_gpu()
    out = []
    for e in ENGINES:
        try:
            avail = bool(e["probe"]())
            reason = "" if avail else ("未配置" if e["kind"] == "cloud-keyed" else "未部署/未探测到")
        except Exception as exc:  # noqa: BLE001
            avail, reason = False, str(exc)[:80]
        item = {"id": e["id"], "name": e["name"], "kind": e["kind"], "available": avail,
                "reason": reason, "gpu": gpu, "setup": e["setup"],
                "config_fields": [{"key": k, "label": l,
                                   "secret": (k.split(".")[0], k.split(".")[-1]) in SECRET_FIELDS
                                   or k.split(".")[-1] in ("secret_key", "access_key_secret", "token"),
                                   "value": _field_value(k)}
                                  for k, l in e["config_fields"]]}
        if e["id"] == "kokoro" and avail and kokoro_onnx_ready():
            item["rtf"] = round(measure_kokoro_rtf(), 2)
        out.append(item)
    return out


def _field_value(key: str) -> str:
    if key == "generic_template":
        return CFG["generic_template"]
    section, field = key.split(".", 1)
    val = CFG.get(section, {}).get(field, "")
    return mask(val) if (section, field) in SECRET_FIELDS else val


def auto_engine() -> str:
    states = {s["id"]: s for s in engine_states()}
    for eid in ["kokoro", "cosyvoice", "gptsovits"]:
        st = states.get(eid)
        if not st or not st["available"]:
            continue
        if eid == "kokoro" and st.get("rtf", 0) > RTF_AUTO_LIMIT:
            continue
        return eid
    for eid in ["edge", "tencent", "aliyun", "volc", "generic"]:
        if states.get(eid, {}).get("available"):
            return eid
    return "edge"


def voices_of(engine_id: str) -> list[dict]:
    e = engine_by_id(engine_id)
    if e is None:
        return []
    if engine_id == "edge":
        import edge_tts
        raw = asyncio.run(edge_tts.list_voices())
        return [{"id": v["ShortName"], "name": EDGE_VOICE_ALIAS.get(
                     v["ShortName"], f"{v['ShortName']} · {v.get('Gender', '')}"),
                 "gender": v.get("Gender", "")} for v in raw]
    if engine_id == "kokoro":
        # 直接读音色库的 key，避免写死后与模型版本对不上；只给中文音色，女声在前按编号排
        ids = [i for i in kokoro_voice_ids() if i.startswith(("zf_", "zm_"))]
        ids.sort(key=lambda i: (0 if i.startswith("zf_") else 1, i))
        return [{"id": i, "name": _kokoro_zh_name(i),
                 "gender": "female" if i.startswith("zf_") else "male"} for i in ids]
    if e["voices"] is None:
        return []
    return [{"id": i, "name": n} for i, n in e["voices"]]


def engine_by_id(engine_id: str) -> dict | None:
    return next((x for x in ENGINES if x["id"] == engine_id), None)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # 静音
        pass

    def _send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            # 客户端在音频合成回来之前就断开(切段/关页/重新起读很常见):
            # 属于正常取消, 不该打整段 traceback 把日志刷满
            pass

    def _send_json(self, obj: dict | list, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json")

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw or b"{}")
            return data if isinstance(data, dict) else {}
        except Exception:  # noqa: BLE001
            return {}

    def do_OPTIONS(self):
        # CORS 预检: 浏览器 POST application/json 必先发 OPTIONS, 缺此处理则 501 挡掉全部配置/验证请求
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path == "/config":
            patch = self._body()
            apply_config(patch)
            self._send_json(masked_config())
        elif parsed.path == "/test":
            body = self._body()
            engine_id = body.get("engine", "auto")
            if engine_id == "auto":
                engine_id = auto_engine()
            engine = engine_by_id(engine_id)
            if engine is None:
                self._send_json({"ok": False, "error": "unknown engine"}, 404)
                return
            voice = body.get("voice") or DEFAULT_VOICE.get(engine_id, "")
            t0 = time.monotonic()
            try:
                engine["synth"]("配置验证：合成测试。", voice)
                self._send_json({"ok": True, "ms": int((time.monotonic() - t0) * 1000)})
            except Exception as exc:  # noqa: BLE001
                self._send_json({"ok": False, "error": str(exc)[:300]})
        else:
            self._send_json({"error": "not found"}, 404)

    def do_GET(self):
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        if parsed.path == "/health":
            self._send(200, b"ok", "text/plain")
        elif parsed.path == "/engines":
            self._send_json({"gpu": has_gpu(), "auto": auto_engine(), "engines": engine_states()})
        elif parsed.path == "/config":
            self._send_json(masked_config())
        elif parsed.path == "/voices":
            self._send_json(voices_of((qs.get("engine") or ["edge"])[0]))
        elif parsed.path == "/tts":
            text = (qs.get("text") or [""])[0].strip()
            engine_id = (qs.get("engine") or ["auto"])[0]
            if engine_id == "auto":
                engine_id = auto_engine()
            voice = (qs.get("voice") or [DEFAULT_VOICE.get(engine_id, "")])[0]
            if not text:
                self._send(400, b"missing text", "text/plain")
                return
            engine = engine_by_id(engine_id)
            if engine is None:
                self._send(404, b"unknown engine", "text/plain")
                return
            rate = parse_rate((qs.get("rate") or ["1"])[0])
            try:
                # 合成端支持倍速的引擎直接吃 rate；其余保持原签名
                if engine_id == "edge":
                    audio, ctype = synth_edge(text, voice, rate)
                elif engine_id == "kokoro":
                    audio, ctype = synth_kokoro(text, voice, rate)
                else:
                    audio, ctype = engine["synth"](text, voice)
            except Exception as exc:  # noqa: BLE001
                self._send(502, f"{engine_id}: {exc}".encode()[:400], "text/plain")
                return
            self._send(200, audio, ctype)
        else:
            self._send(404, b"not found", "text/plain")


def _warm_kokoro() -> None:
    """后台预加载模型与 G2P：约 2 秒，别让第一段朗读干等。"""
    if not kokoro_onnx_ready():
        return
    try:
        t0 = time.monotonic()
        kokoro_instance()
        kokoro_g2p()
        rtf = measure_kokoro_rtf()
        print(f"[kokoro] 预热完成 {time.monotonic() - t0:.1f}s, rtf={rtf:.2f}", flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"[kokoro] 预热失败: {type(exc).__name__}: {exc}", flush=True)


if __name__ == "__main__":
    load_config()
    Thread(target=_warm_kokoro, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()

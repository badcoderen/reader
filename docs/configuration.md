# 配置与部署

部署者需要知道的：数据落在哪、有哪些环境变量、反代要注意什么、可选组件怎么接。

## 数据目录

compose 默认挂 `deploy/storage/`(容器内 `/storage/storage`), 内含:

- `reader.db` — SQLite 主库(书架/书源/进度/缓存/用户)
- `reader.db.bak-*` — 启动前自动快照(保留 5 份, `READER_DB_BACKUP=0` 关)
- 封面/本地书/WebDAV 数据

## 本地书库(NAS/宿主机目录)

不想逐本上传时, 把宿主机上的书目录**挂进书仓**就行 —— 文件放进去几秒内自动解析入架, 不用重启、不用点导入。

容器内的书仓目录是 `storage/data/<命名空间>/books/`(递归扫描子目录)。compose 加一行只读挂载:

```yaml
    volumes:
      - ./reader-data/storage:/storage/storage
      # 宿主机书目录 → 书仓子目录(只读, reader 不会改动原文件)
      - "/volume1/books/小说:/storage/storage/data/badcode/books/小说:ro"
```

`badcode` 是**用户命名空间**(`users.user_namespace`, 单用户模式是 `default`), 挂错命名空间就只在别人的书架里。多用户部署可以给每个成员挂各自目录。

机制说明:

- **新增/修改**: 文件出现或 mtime、大小变化 → 重新解析章节并更新书籍(保留阅读进度/书签/分组)。监听靠 inotify, bind mount 内同样生效, 实测 10s 内入库。
- **删除**: 只把书标记为「文件已删」, 书架、进度、章节全部保留; 文件放回来自动重链, 不会重复导入。
- **书名/作者**: 从文件名推断 —— `书名.txt`、`书名 作者：xx.txt`、`《书名》作者：xx.txt`、`书名 by xx.txt`; 批量书库的编号前缀(`0001001.盘龙`、`106网游之格斗`、`12_书名`)会自动去掉; 单字书名(「明」)保留。
- **支持格式**: `epub / txt / mobi / azw3 / pdf / fb2 / docx / cbz / umd`(TXT 自动识别 UTF-8 / UTF-16 / GBK)。
- **TXT 分章**: 用内置规则, 可在「设置 → TXT 目录规则」里覆盖; 识别不出章节时会按 1 万字切块。
- **容量**: 每本约 5–10 MB 库空间(百万字级网文), 一次挂几千册会连续解析很久(CPU 单核跑满、库涨数 GB), 建议先挂一个子目录, 观察稳定后再加第二个。
- 单用户部署也可用环境变量 `READER_LOCAL_BOOK_DIR=/books` 直接指定目录(该变量只映射 `default` 命名空间)。

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `READER_APP_WORKDIR` | 当前目录 | 数据根(其 `storage/` 子目录存库与资产) |
| `READER_APP_SECURE` | false | 多用户 secure 模式开关 |
| `READER_APP_INVITECODE` | - | secure 模式注册邀请码 |
| `READER_SERVER_PORT` | 8080 | 容器监听端口(compose 用 `READER_PORT` 映射宿主端口) |
| `READER_TOC_CACHE_TTL_MS` | 86400000 | 目录缓存 TTL(24h) |
| `READER_DB_BACKUP` | 1 | 启动前 db 快照开关(0 关) |
| `READER_AUTO_BACKUP_HOUR` | 3 | 每日 WebDAV zip 备份时刻(0-23) |
| `READER_HTTP_RETRIES` | 2 | 搜索/抓取单源重试次数(compose 默认 1, 死源排空更快) |
| `SSRF_ALLOW_PRIVATE` | false | 图片代理/TTS/登录检测允许私网地址(内网 TTS 等自建场景) |
| `READER_ALLOW_PRIVATE_SOURCE` | false | 书源抓取允许私网/回环地址(局域网书源、本地测试源才开; 默认拦截防 SSRF) |
| `READER_AI_BASE_URL` | 空 | OpenAI 兼容端点(如 `http://octopus:8080/v1`); 与 KEY 同时非空才启用 AI 面板 |
| `READER_AI_API_KEY` | 空 | 上述端点密钥 |
| `READER_AI_MODEL` | deepseek-v4.1-flash | 模型名(支持推理模型, 思考过程不显示) |
| `READER_AI_MAX_TOKENS` | 3500 | 单次回答上限(0 = 不限制, 推理模型思考也吃预算) |
| `READER_DICT_ONLINE` | 1 | 词典在线兜底开关(本地未命中时有道查询, 缓存 30 天) |
| `READER_DICT_DIR` | /app/dict | 离线词典原始数据目录(ecdict.csv / word.json / ci.json / idiom.json) |
| `READER_CAMOUFOX_URL` | - | 外置 camoufox 服务地址; 缺省容器内自 spawn |
| `READER_BROWSER_FIRST` | 1 | 抓取优先经浏览器反检测; 0 恢复直连优先(compose 默认 0) |
| `READER_JSDELIVR_MIRROR` | jsd.onmicrosoft.cn | 导入远程书源时 jsDelivr 域名的镜像 host(路径格式与 jsDelivr 一致) |

**导入远程书源为什么要镜像**: `yckceo.com/yuedu/shuyuans/json/id/*.json` 这类分发站自身只是 302 跳板, 真身放在 jsDelivr 的 `gcore/cdn/fastly.jsdelivr.net/gh/...`。国内直连 jsDelivr 是「响应头秒回、body 传不完」(大文件被限速到几 KB/s), 9MB 的合集在旧版 15s 超时内必然失败, 现象就是「远程书源链接错误」。现在导入走专用通路: 关闭自动跳转、自己逐跳跟并做 SSRF 校验, 一旦命中 jsDelivr 家族就改投镜像 host, 超时放宽到 90s、上限 64MB。镜像不可用时可用 `READER_JSDELIVR_MIRROR` 换成别的同格式镜像(如 `jsd.cdn.zzko.cn`)。

**运行时可调(无需重启/重建)**: 设置页「搜索 → 单源搜索超时」(3-60s, 即时保存, 随每次搜索请求下发)。

镜像构建为 cargo-chef 三段式, 依赖层命中缓存时 src 改动只编本 crate; 本地开发见 [AGENTS.md](../AGENTS.md)。

**CF 质询/浏览器自动登录**: 镜像内置 camoufox Python 求解器脚本, 但**不内置浏览器二进制**(~600MB, 容器内环境兼容性不可靠)。需要浏览器自动登录时, 在宿主机跑:
```bash
pip install camoufox && python -m camoufox fetch
python scripts/camoufox_solver.py
```
再给容器设 `READER_CAMOUFOX_URL=http://<宿主机IP>:<端口>`。未配置时施报「camoufox 求解服务启动失败」并缓存, 不影响直连抓取。

## 反代(通常不需要)

默认**不需要任何反代**: 容器单端口直服前端与全部 API, 局域网/内网穿透直接用。
仅当你需要 HTTPS(公网访问建议)时才自备反代, 届时注意三点:

1. SSE 路径(`/reader3/*SSE`)不压缩、关代理缓冲, 否则搜索流式失效
2. **HTML 永不缓存**: `/` 与 `/reader3/*` 必须 no-cache/不缓存; 只允许缓存 `/static/*`(前端哈希产物, 容器已发 immutable); `/assets/*` 是用户封面存储路由, 勿加 immutable。给 HTML 加缓存会导致旧 index.html 引用旧 chunk 哈希 → 整页 404(常见事故)
3. 参考 `deploy/Caddyfile.example`

容器自身已发正确缓存头(HTML no-cache + Surrogate-Control: no-store; /static/* immutable), 无代理部署天然自洽。

---


## 可选组件

### TTS 网关(朗读)

阅读器 TTS 走独立网关(单文件 Python, `deploy/tts-gateway.py`):

```bash
pip install edge-tts
python3 tts-gateway.py        # 默认 :9912, 配置 ~/.local/share/tts-gateway-config.json
```

- 引擎: `kokoro`(本地离线, 见下) / `edge`(免费云神经音, 中文音色内置筛选) / 腾讯/阿里/火山等密钥云
- 前端「设置 → 阅读偏好 → TTS」网关地址填 `http://<运行网关的机器IP>:9912`(无反代时直连); 若配了反代也可留空走同源 `/tts-gateway`
- 不装网关: 朗读自动降级为浏览器系统语音

**语速**(`/tts?...&rate=1.25`): 倍率交给合成端做 prosody 变速, 比播放端 `playbackRate`
拉伸干净(不变调、无金属音)。`edge` 与 `kokoro` 在合成端支持, 其他引擎忽略该参数。

**容器部署**(NAS 上的推荐姿势, 与 compose 同网络):

```dockerfile
FROM python:3.11-slim
RUN pip install --no-cache-dir edge-tts==7.4.1
RUN mkdir -p /root/.local/share          # 首启要写配置文件, 目录缺了会起不来
COPY tts-gateway.py /app/server.py
CMD ["python3", "-u", "/app/server.py"]
```

nginx 侧按同源反代(前端 `ttsGatewayUrl` 留空即走这里), 注意要用变量 + Docker 内置
DNS, 否则网关没起来时 nginx 会因解析失败一起挂:

```nginx
resolver 127.0.0.11 valid=10s ipv6=off;
set $tts_gateway tts-gateway;
location /tts-gateway/ {
    rewrite ^/tts-gateway/(.*)$ /$1 break;
    proxy_pass http://$tts_gateway:9912;
    proxy_buffering off;        # 音频边合成边回, 别攒满再发
    proxy_read_timeout 300s;
}
```

**长段落**: 前端按 200 字把长段切块再逐块合成(网关单次请求有 500 字截断,
整段发过去会静默丢掉后半段)。切块后高亮仍停在原段落, 靠预取衔接, 听感是连续的。

### Kokoro 本地离线合成

Kokoro-82M 中文版(v1.1-zh)跑 ONNX, 不需要 GPU。8 核 Ryzen 实测 RTF 0.21, 比实时快约
5 倍; 完全离线, 不受微软侧限流影响, 断网也能念。

三个文件放同一目录(`endpoints.kokoro_onnx_dir`, 容器里默认 `/models`):

| 文件 | 大小 | 说明 |
|---|---|---|
| `kokoro-v1.1-zh.fp16.onnx` | 156MB | 半精度权重, 体积与质量均衡(int8 114MB / 全精度 326MB) |
| `voices-v1.1-zh.bin` | 52MB | 100 个中文音色(`zf_*` 女声 / `zm_*` 男声) |
| `config.json` | 3KB | 词表配置, **缺了 token 与音素映射错位, 念出来是噪音** |

```bash
BASE=https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1
curl -LO $BASE/kokoro-v1.1-zh.fp16.onnx
curl -LO $BASE/voices-v1.1-zh.bin
curl -L -o config.json \
  https://hf-mirror.com/hexgrad/Kokoro-82M-v1.1-zh/resolve/main/config.json
```

依赖: `kokoro-onnx`、`misaki[zh]`(jieba 分词/多音字/数字转读/注音)、`soundfile`、
`espeakng-loader`(中英混排时英文转音素, pip 包自带 espeak-ng 与音库, 不必装系统包)。

- 中文**必须**用 v1.1-zh: v1.0 是纯英文模型, 喂中文只会得到噪音
- 音素化后 `言`/`文`/`我` 这类汉字是 Kokoro 的词表设计(分别代表 `ㄧㄢ`/`ㄨㄣ`/`ㄨㄛ`),
  不是乱码; 词表只有 171 个 token, 靠汉字压缩复合韵母
- 音色 ID 是 `zf_001` 这类编号、无语义名, 网关按「女声 001 / 男声 009」列出
- 换引擎后残留的旧音色名(如 edge 的 `zh-CN-YunxiNeural`)网关会回落到默认音色, 不会 502
- 默认音色 `zf_001`; `auto` 在 kokoro 可用且 RTF ≤ 1.2 时优先选它(慢机器上自动让位给 edge)
- 服务启动后台预热(模型 + G2P 约 4 秒), 第一段朗读不必等冷启动

### 词典(选中查词)

镜像默认内置离线词典(构建期下载 ECDICT 英汉 + 新华字典字词/成语, MIT),
本地未命中时自动走**在线兜底**(有道 jsonapi 免密钥: 释义/百科/网络释义), 结果缓存 30 天;
`READER_DICT_ONLINE=0` 可关成纯离线:

- 数据目录: 镜像内 `/app/dict`(可用 `READER_DICT_DIR` 覆盖挂载自己的数据)
- 首次启动后台导入为 `{数据目录}/dict.sqlite`(索引库, 之后查询毫秒级); 导入期间查词返回「查询中」自动轮询
- 不需要词典: 构建时 `--build-arg WITH_DICT=0` 跳过(镜像小 ~130MB), 查词入口提示未安装

### camoufox(反爬求解)

镜像已内置(pip 包 + Firefox 二进制), 遇验证码/Cloudflare 质询自动 spawn 求解, 无需配置。源站普遍直连可达时可设 `READER_BROWSER_FIRST=0` 提速。

---


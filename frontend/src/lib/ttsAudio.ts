/**
 * iOS 锁屏/后台续读的三件套 —— 缺一样锁屏就断:
 *
 * 1) 播放元素必须挂在 DOM 上。`new Audio()` 造出来的游离节点在页面进后台后会被
 *    系统当无主资源回收, 表现就是「一锁屏就没声」。
 * 2) `navigator.audioSession.type = "playback"` (iOS 17.4+/Safari 17.4+)。默认
 *    `auto` 时系统把网页音频判为音效, 锁屏立即静音; 声明 playback 才按媒体播放续走。
 * 3) MediaSession 元数据 + playbackState。系统不认媒体会话时, 锁屏几十秒后会回收
 *    音频会话; 有了它锁屏才会出控制条, 也能响应耳机/锁屏按键。
 */

/** 播放元素池: 两枚够用 —— 当前段与下一段交替, 段间几乎零空隙 */
const POOL_SIZE = 2;

let pool: HTMLAudioElement[] = [];

function createAudioElement(): HTMLAudioElement {
  const el = document.createElement("audio");
  el.preload = "auto";
  el.setAttribute("playsinline", "true");
  el.setAttribute("webkit-playsinline", "true");
  el.setAttribute("x5-playsinline", "true");
  // display:none 会被部分内核当成不可播放; 零尺寸浮层最稳
  el.style.position = "fixed";
  el.style.left = "0";
  el.style.bottom = "0";
  el.style.width = "0";
  el.style.height = "0";
  el.style.opacity = "0";
  el.style.pointerEvents = "none";
  document.body.appendChild(el);
  return el;
}

/** 取播放池 (首次调用建元素并挂到 body) */
export function getAudioPool(): HTMLAudioElement[] {
  if (typeof document === "undefined") {
    return [];
  }
  if (pool.length === 0) {
    pool = Array.from({ length: POOL_SIZE }, createAudioElement);
  }
  return pool;
}

/** 取一枚当前没在用的元素 (池不够时补建, 保证不与正在播的元素撞车) */
export function takeIdleAudio(current: HTMLAudioElement | null): HTMLAudioElement {
  const list = getAudioPool();
  const idle = list.find((el) => el !== current);
  if (idle !== undefined) {
    return idle;
  }
  const extra = createAudioElement();
  pool = [...list, extra];
  return extra;
}

/** 归还元素: 先解绑回调再断 src —— 顺序反了会收到一次多余的 abort/error 事件 */
export function parkAudio(el: HTMLAudioElement | null): void {
  if (el === null) {
    return;
  }
  el.onended = null;
  el.onerror = null;
  el.ontimeupdate = null;
  try {
    el.pause();
  } catch {
    /* 已卸载的元素 pause 会抛 */
  }
  el.removeAttribute("src");
  try {
    el.load();
  } catch {
    /* 同上 */
  }
}

interface AudioSessionLike {
  type: string;
}

/** 声明这是「媒体播放」而非「网页音效」: 锁屏/切后台不被静音的前提 */
export function markPlaybackSession(): void {
  if (typeof navigator === "undefined") {
    return;
  }
  const holder = navigator as Navigator & { audioSession?: AudioSessionLike };
  const session = holder.audioSession;
  if (session === undefined) {
    return;
  }
  try {
    session.type = "playback";
  } catch {
    /* 老 Safari 该属性只读 */
  }
}

export interface MediaTrackInfo {
  title: string;
  artist: string;
}

/** 锁屏/控制中心显示的曲目信息 (锁屏控件没有它就不出现) */
export function updateMediaMetadata(info: MediaTrackInfo): void {
  if (!("mediaSession" in navigator) || typeof MediaMetadata === "undefined") {
    return;
  }
  const current = navigator.mediaSession.metadata;
  if (current !== null && current.title === info.title && current.artist === info.artist) {
    return;
  }
  try {
    navigator.mediaSession.metadata = new MediaMetadata({
      title: info.title,
      artist: info.artist,
      album: "半页斋",
    });
  } catch {
    /* 部分内核限制构造 */
  }
}

export function updatePlaybackState(state: MediaSessionPlaybackState): void {
  if (!("mediaSession" in navigator)) {
    return;
  }
  try {
    navigator.mediaSession.playbackState = state;
  } catch {
    /* 忽略 */
  }
}

/**
 * 锁屏进度条。duration 必须 > 0 且 position 不超 duration, 否则整条 API 抛错,
 * 锁屏控件会显示成「未知时长」。
 */
export function updateMediaPosition(duration: number, position: number, rate: number): void {
  if (!("mediaSession" in navigator) || !Number.isFinite(duration) || duration <= 0) {
    return;
  }
  try {
    navigator.mediaSession.setPositionState({
      duration,
      playbackRate: Number.isFinite(rate) && rate > 0 ? rate : 1,
      position: Math.min(Math.max(position, 0), duration),
    });
  } catch {
    /* 忽略 */
  }
}

export type MediaActionName =
  | "play"
  | "pause"
  | "stop"
  | "previoustrack"
  | "nexttrack"
  | "seekbackward"
  | "seekforward";

/** 绑定锁屏/耳机按键; 内核不支持的 action 会抛, 逐个兜 */
export function bindMediaActions(
  handlers: Partial<Record<MediaActionName, (() => void) | null>>,
): void {
  if (!("mediaSession" in navigator)) {
    return;
  }
  for (const [action, handler] of Object.entries(handlers)) {
    try {
      navigator.mediaSession.setActionHandler(action as MediaActionName, handler ?? null);
    } catch {
      /* 该内核没有这个 action */
    }
  }
}

import { ChevronDown, List, Pause, Play, SkipBack, SkipForward, X } from "lucide-react";
import * as React from "react";

import { Button, IconButton, Switch, cn } from "@/components/ui";
import type { UseTtsResult } from "@/hooks/useTts";
import { ROLE_TYPE_LABEL, ROLE_TYPES } from "@/lib/ttsRoles";
import { TTS_RATE_RANGE } from "@/stores/settings-store";

export interface TtsBarProps {
  /** useTts 的返回值: 朗读状态 + 全部控件绑定 */
  tts: UseTtsResult;
  /** 书名（全屏页顶部小字） */
  bookName?: string;
  /** 当前章节名（播放栏主文案） */
  chapterTitle?: string;
  /** 打开目录（全屏页底部） */
  onOpenToc?: () => void;
}

/** 语速展示: 1.0x / 1.2x */
function rateLabel(rate: number): string {
  return `${rate.toFixed(1)}x`;
}

/**
 * 朗读播放栏（方案 B）：底部常驻一条 + 点击展开全屏播放页。
 *
 * 和旧版的区别：旧版把引擎/音色/语速/连读全平铺在一条里，七个控件互相挤，像工具面板。
 * 现在单音色模式下没必要现场换引擎和音色（音色在设置里定好、角色音色按类型配死），
 * 播放栏只留「播放暂停 / 上一段 / 下一段 / 展开」，其余收进全屏页。
 *
 * mb-14 让开常显的章节栏；安全区由容器的 ui-safe-b 补。
 * memo: 阅读页随滚动逐帧重渲染，tts 引用稳定时这条栏不必跟着动。
 */
export const TtsBar = React.memo(function TtsBar({
  tts,
  bookName,
  chapterTitle,
  onOpenToc,
}: TtsBarProps) {
  const [expanded, setExpanded] = React.useState(false);

  // 朗读结束后收掉全屏页：否则下次起读会直接顶在全屏上
  React.useEffect(() => {
    if (tts.status === "idle") {
      setExpanded(false);
    }
  }, [tts.status]);

  if (tts.status === "idle") {
    return null;
  }
  const playing = tts.status === "playing";

  return (
    <>
      <div className="ui-safe-b pointer-events-none absolute inset-x-0 bottom-0 z-40 flex justify-center px-3 sm:px-0">
        <div
          role="group"
          aria-label="朗读控制"
          className="pointer-events-auto mb-14 w-full max-w-md overflow-hidden rounded-2xl border border-border/70 bg-surface/95 shadow-[0_10px_30px_-14px_rgba(0,0,0,0.4)] backdrop-blur-md"
        >
          {/* 播放时呼吸的细线：不假装进度百分比（这里没有真实时长） */}
          <div className="h-0.5 w-full overflow-hidden bg-border/50">
            <div
              className={cn(
                "h-full w-1/3 rounded-full bg-accent transition-opacity duration-700",
                playing ? "animate-pulse" : "opacity-40",
              )}
            />
          </div>

          <div className="flex items-center gap-2 px-2.5 py-2">
            <button
              type="button"
              aria-label={playing ? "暂停朗读" : "继续朗读"}
              onClick={playing ? tts.pause : tts.resume}
              className="flex size-10 flex-none items-center justify-center rounded-full bg-accent text-accent-foreground shadow-sm transition-transform active:scale-95"
            >
              {playing ? (
                <Pause className="size-4 fill-current" />
              ) : (
                <Play className="size-4 translate-x-px fill-current" />
              )}
            </button>

            <button
              type="button"
              onClick={() => setExpanded(true)}
              className="min-w-0 flex-1 text-left"
              aria-label="展开播放页"
            >
              <p className="truncate text-sm font-medium">{chapterTitle || "朗读中"}</p>
              <p className="truncate text-[11px] text-muted-foreground">
                {playing ? "正在朗读" : "已暂停"} · {rateLabel(tts.rate)}
              </p>
            </button>

            <IconButton
              size="sm"
              variant="ghost"
              tooltip="上一段"
              aria-label="上一段"
              onClick={() => tts.step(-1)}
            >
              <SkipBack className="size-4" />
            </IconButton>
            <IconButton
              size="sm"
              variant="ghost"
              tooltip="下一段"
              aria-label="下一段"
              onClick={() => tts.step(1)}
            >
              <SkipForward className="size-4" />
            </IconButton>
            <IconButton
              size="sm"
              variant="ghost"
              tooltip="展开播放页"
              aria-label="展开播放页"
              onClick={() => setExpanded(true)}
            >
              <ChevronDown className="size-4 rotate-180" />
            </IconButton>
          </div>
        </div>
      </div>

      {expanded ? (
        <TtsPlayerSheet
          tts={tts}
          bookName={bookName}
          chapterTitle={chapterTitle}
          onClose={() => setExpanded(false)}
          onOpenToc={onOpenToc}
        />
      ) : null}
    </>
  );
});

/** 全屏播放页：听书时的主要界面，大字、少控件 */
function TtsPlayerSheet({
  tts,
  bookName,
  chapterTitle,
  onClose,
  onOpenToc,
}: {
  tts: UseTtsResult;
  bookName?: string;
  chapterTitle?: string;
  onClose: () => void;
  onOpenToc?: () => void;
}) {
  const playing = tts.status === "playing";
  const step = TTS_RATE_RANGE.step;

  return (
    <div className="fixed inset-0 z-50 flex flex-col bg-background">
      <header className="flex items-center justify-between px-4 pt-[max(1rem,env(safe-area-inset-top))]">
        <IconButton variant="ghost" aria-label="收起播放页" tooltip="收起" onClick={onClose}>
          <ChevronDown />
        </IconButton>
        <span className="text-[11px] tracking-[0.2em] text-muted-foreground">正在朗读</span>
        <IconButton
          variant="ghost"
          aria-label="停止朗读"
          tooltip="停止"
          onClick={() => {
            tts.stop();
            onClose();
          }}
        >
          <X />
        </IconButton>
      </header>

      <div className="flex min-h-0 flex-1 flex-col items-center justify-center gap-4 px-8 text-center">
        {bookName ? (
          <p className="max-w-full truncate text-xs tracking-wide text-muted-foreground">
            {bookName}
          </p>
        ) : null}
        <h1 className="text-[22px] leading-snug font-semibold text-balance">
          {chapterTitle || "朗读中"}
        </h1>
        <p className="text-xs text-muted-foreground">
          {playing ? "朗读中 · 锁屏可继续" : "已暂停"}
        </p>
      </div>

      <div className="flex items-center justify-center gap-7 pb-6">
        <IconButton
          variant="ghost"
          aria-label="上一段"
          tooltip="上一段"
          className="size-12"
          onClick={() => tts.step(-1)}
        >
          <SkipBack className="size-6" />
        </IconButton>
        <button
          type="button"
          aria-label={playing ? "暂停朗读" : "继续朗读"}
          onClick={playing ? tts.pause : tts.resume}
          className="flex size-16 items-center justify-center rounded-full bg-accent text-accent-foreground shadow-lg transition-transform active:scale-95"
        >
          {playing ? (
            <Pause className="size-6 fill-current" />
          ) : (
            <Play className="size-6 translate-x-0.5 fill-current" />
          )}
        </button>
        <IconButton
          variant="ghost"
          aria-label="下一段"
          tooltip="下一段"
          className="size-12"
          onClick={() => tts.step(1)}
        >
          <SkipForward className="size-6" />
        </IconButton>
      </div>

      <div className="mx-4 mb-4 flex flex-col gap-2.5 rounded-2xl border border-border/60 bg-surface/70 p-4">
        <div className="flex items-center justify-between gap-3">
          <span className="text-sm">语速</span>
          <div className="flex items-center gap-2">
            <IconButton
              size="sm"
              variant="secondary"
              aria-label="降低语速"
              disabled={tts.rate <= TTS_RATE_RANGE.min}
              onClick={() =>
                tts.setRate(Math.max(TTS_RATE_RANGE.min, +(tts.rate - step).toFixed(1)))
              }
            >
              <span className="text-base leading-none">−</span>
            </IconButton>
            <span className="w-12 text-center text-sm tabular-nums">{rateLabel(tts.rate)}</span>
            <IconButton
              size="sm"
              variant="secondary"
              aria-label="提高语速"
              disabled={tts.rate >= TTS_RATE_RANGE.max}
              onClick={() =>
                tts.setRate(Math.min(TTS_RATE_RANGE.max, +(tts.rate + step).toFixed(1)))
              }
            >
              <span className="text-base leading-none">+</span>
            </IconButton>
          </div>
        </div>

        <div className="flex items-center justify-between">
          <span className="text-sm">连读下一章</span>
          <Switch
            size="sm"
            checked={tts.autoNext}
            onCheckedChange={tts.setAutoNext}
            aria-label="连读下一章"
          />
        </div>

        <div className="flex items-center justify-between">
          <span className="text-sm">角色音色</span>
          <Switch
            size="sm"
            checked={tts.multiRole}
            onCheckedChange={tts.setMultiRole}
            aria-label="角色音色"
          />
        </div>

        {/* 音色按类型配死（旁白 + 7 类角色），这里只交代一句，不给下拉 */}
        <p className="pt-1 text-[11px] leading-relaxed text-muted-foreground">
          {tts.multiRole
            ? `对白按 ${ROLE_TYPES.length} 类角色自动换声（${ROLE_TYPES.map((t) => ROLE_TYPE_LABEL[t.id]).join(" / ")}），旁白沿用全局音色。`
            : "全篇使用设置里的那一个音色；打开「角色音色」后对白会自动换声。"}
        </p>
      </div>

      <div className="flex items-center justify-center gap-2 pb-[max(1.25rem,env(safe-area-inset-bottom))]">
        {onOpenToc ? (
          <Button
            variant="ghost"
            size="sm"
            onClick={() => {
              onClose();
              onOpenToc();
            }}
          >
            <List className="size-4" />
            章节目录
          </Button>
        ) : null}
      </div>
    </div>
  );
}

import { Play } from "lucide-react";
import * as React from "react";

import {
  Button,
  IconButton,
  Input,
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectSeparator,
  SelectTrigger,
  SelectValue,
  SettingRow,
  toast,
} from "@/components/ui";
import { useVoices } from "@/hooks/useTts";
import { voiceFitsEngine, voiceGender } from "@/lib/ttsRoles";
import {
  DEFAULT_GATEWAY_VOICE,
  EMPTY_GATEWAY_VOICES,
  fetchGatewayTtsAudioUrl,
  fetchTtsAudioUrl,
  filterChineseVoices,
  useTtsGatewayStatus,
  useTtsGatewayVoices,
} from "@/services/httptts";
import { useSettingsStore } from "@/stores/settings-store";

/** 「引擎默认」哨兵: 对应 ttsHttpVoice 空串, 合成时由网关/引擎决定 */
const ENGINE_DEFAULT = "__engine_default__";
/** 「自定义…」哨兵: 展开内联输入, 填清单外的音色名 */
const CUSTOM = "__custom__";

const PREVIEW_TEXT = "这是当前朗读音色的试听，如果听着合适，就保持这个选择。";

/**
 * 朗读音色行 (设置页「朗读与音色」卡):
 * 全局/旁白音色在这里就能改 —— 此前只能等朗读开始后在浮动条里调, 设置页改的都是
 * 「角色音色」, 关着角色朗读时自然一点效果都没有(表现就是「怎么改都是同一个女声」)。
 * 音源为系统音时改成系统语音下拉(ttsVoiceURI), 并说明音色由浏览器/系统提供。
 */
export function TtsVoiceRow() {
  const provider = useSettingsStore((state) => state.ttsProvider);
  const gatewayUrl = useSettingsStore((state) => state.ttsGatewayUrl);
  const httpUrl = useSettingsStore((state) => state.ttsHttpUrl);
  const httpVoice = useSettingsStore((state) => state.ttsHttpVoice);
  const setHttpVoice = useSettingsStore((state) => state.setTtsHttpVoice);
  const voiceURI = useSettingsStore((state) => state.ttsVoiceURI);
  const setVoiceURI = useSettingsStore((state) => state.setTtsVoiceURI);
  const multiRole = useSettingsStore((state) => state.ttsMultiRole);
  const rate = useSettingsStore((state) => state.ttsRate);

  const [customOpen, setCustomOpen] = React.useState(false);
  const [previewing, setPreviewing] = React.useState(false);
  const customRef = React.useRef<HTMLInputElement | null>(null);

  const isSystem = provider === "system";
  const isTemplate = provider === "template";
  const statusQuery = useTtsGatewayStatus(gatewayUrl);
  const status = statusQuery.data ?? null;
  const engine = isSystem || isTemplate ? "" : provider === "auto" ? (status?.auto ?? "") : provider;
  const voicesAll = useTtsGatewayVoices(gatewayUrl, engine).data ?? EMPTY_GATEWAY_VOICES;
  const voices = React.useMemo(
    () => filterChineseVoices(engine, voicesAll),
    [engine, voicesAll],
  );
  const systemVoices = useVoices(typeof window !== "undefined" && "speechSynthesis" in window);
  const chineseSystemVoices = React.useMemo(() => {
    const zh = systemVoices.filter((voice) => voice.lang.toLowerCase().startsWith("zh"));
    return zh.length > 0 ? zh : systemVoices;
  }, [systemVoices]);

  // 跨引擎残留的音色 (上次用 edge、这次解析成 kokoro) 不参与回显, 视作「引擎默认」,
  // 否则界面显示一个发不出去的名字, 读出来却还是默认音色 —— 正是「显示和发音对不上」的来源
  const effectiveVoice = voiceFitsEngine(engine, httpVoice) ? httpVoice : "";
  const engineDefaultVoice =
    DEFAULT_GATEWAY_VOICE[engine] ?? voices.find((voice) => voice.id !== "")?.id ?? "";
  const engineName = status?.engines.find((entry) => entry.id === engine)?.name ?? engine;

  const playBlob = (url: string): void => {
    const audio = new Audio(url);
    const done = (): void => {
      URL.revokeObjectURL(url);
      setPreviewing(false);
    };
    audio.onended = done;
    audio.onerror = done;
    void audio.play().catch(done);
  };

  const preview = (): void => {
    setPreviewing(true);
    const fail = (error: unknown): void => {
      toast.error(error instanceof Error ? error.message : "试听失败");
      setPreviewing(false);
    };
    if (isSystem) {
      const supported = typeof window !== "undefined" && "speechSynthesis" in window;
      if (!supported) {
        fail(new Error("当前浏览器不支持系统语音"));
        return;
      }
      const utterance = new SpeechSynthesisUtterance(PREVIEW_TEXT);
      const picked = chineseSystemVoices.find((voice) => voice.voiceURI === voiceURI) ?? null;
      utterance.rate = rate;
      if (picked === null) {
        utterance.lang = "zh-CN";
      } else {
        utterance.voice = picked;
        utterance.lang = picked.lang;
      }
      utterance.onend = () => setPreviewing(false);
      utterance.onerror = () => setPreviewing(false);
      window.speechSynthesis.speak(utterance);
      return;
    }
    if (isTemplate) {
      fetchTtsAudioUrl(httpUrl, PREVIEW_TEXT, effectiveVoice).then(playBlob).catch(fail);
      return;
    }
    if (engine === "") {
      fail(new Error("引擎还在解析, 稍后再试"));
      return;
    }
    // 空音色交给网关用引擎默认音色, 与朗读时的解析口径一致
    fetchGatewayTtsAudioUrl(gatewayUrl, PREVIEW_TEXT, effectiveVoice, engine, rate)
      .then(playBlob)
      .catch(fail);
  };

  const groups = React.useMemo(() => {
    const female = voices.filter((voice) => voiceGender(voice) === "female");
    const male = voices.filter((voice) => voiceGender(voice) === "male");
    const other = voices.filter((voice) => voiceGender(voice) === "other");
    return [
      { id: "female", label: `女声 · ${String(female.length)}`, items: female },
      { id: "male", label: `男声 · ${String(male.length)}`, items: male },
      { id: "other", label: `其他 · ${String(other.length)}`, items: other },
    ].filter((group) => group.items.length > 0);
  }, [voices]);

  if (isSystem) {
    return (
      <SettingRow
        label="朗读音色"
        value={
          chineseSystemVoices.length === 0
            ? "系统里没有可用语音, 只能使用浏览器默认合成器"
            : "系统音源的音色由操作系统提供; 想用更多音色请把音源换成网关或自定义模板"
        }
      >
        <Select
          value={voiceURI === "" ? ENGINE_DEFAULT : voiceURI}
          onValueChange={(next) => setVoiceURI(next === ENGINE_DEFAULT ? "" : next)}
        >
          <SelectTrigger size="sm" aria-label="系统语音" className="w-56 min-w-0">
            <span className="min-w-0 flex-1 truncate text-left">
              <SelectValue placeholder="默认语音" />
            </span>
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ENGINE_DEFAULT}>默认语音 (优先中文)</SelectItem>
            {chineseSystemVoices.map((voice) => (
              <SelectItem key={voice.voiceURI} value={voice.voiceURI}>
                <span className="truncate">{voice.name}</span>
                <span className="ml-1.5 text-xs text-muted-foreground">{voice.lang}</span>
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <IconButton
          size="sm"
          variant="ghost"
          aria-label="试听朗读音色"
          tooltip="试听"
          loading={previewing}
          onClick={preview}
        >
          <Play aria-hidden />
        </IconButton>
      </SettingRow>
    );
  }

  const value = effectiveVoice === "" ? ENGINE_DEFAULT : effectiveVoice;
  const inList = voices.some((voice) => voice.id === effectiveVoice);

  return (
    <SettingRow
      label="朗读音色"
      value={
        statusQuery.isError && !isTemplate
          ? "网关不可达: 朗读会回退系统音, 那时音色由系统决定 (常见的「怎么改都是同一个女声」)"
          : multiRole
            ? `旁白音色${engineName === "" ? "" : ` · 当前引擎 ${engineName}`}; 对白按「角色音色」卡里的类型音色朗读`
            : `全部正文都用这个音色${engineName === "" ? "" : ` · 当前引擎 ${engineName}`}; 想让对白分角色, 去下方「角色音色」卡开启`
      }
    >
      {customOpen ? (
        <form
          className="flex items-center gap-1"
          onSubmit={(event) => {
            event.preventDefault();
            const next = customRef.current?.value.trim() ?? "";
            if (next !== "") {
              setHttpVoice(next);
            }
            setCustomOpen(false);
          }}
        >
          <Input
            ref={customRef}
            size="sm"
            className="w-48"
            defaultValue={effectiveVoice}
            placeholder="如 zf_018 / zh-CN-YunxiaNeural"
            aria-label="自定义音色名"
            autoFocus
          />
          <Button size="sm" variant="secondary" type="submit">
            确定
          </Button>
        </form>
      ) : (
        <Select
          value={value}
          onValueChange={(next) => {
            if (next === CUSTOM) {
              setCustomOpen(true);
              return;
            }
            setHttpVoice(next === ENGINE_DEFAULT ? "" : next);
          }}
        >
          <SelectTrigger size="sm" aria-label="朗读音色" className="w-56 min-w-0">
            <span className="min-w-0 flex-1 truncate text-left">
              <SelectValue placeholder="音色" />
            </span>
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ENGINE_DEFAULT}>
              <span className="truncate">引擎默认</span>
              {engineDefaultVoice === "" ? null : (
                <span className="ml-1.5 text-xs text-muted-foreground">{engineDefaultVoice}</span>
              )}
            </SelectItem>
            {groups.map((group) => (
              <SelectGroup key={group.id}>
                <SelectSeparator />
                <SelectLabel>{group.label}</SelectLabel>
                {group.items.map((voice) => (
                  <SelectItem key={voice.id} value={voice.id} title={voice.id}>
                    <span className="truncate">{voice.name || voice.id}</span>
                  </SelectItem>
                ))}
              </SelectGroup>
            ))}
            {effectiveVoice !== "" && !inList ? (
              <SelectItem value={effectiveVoice}>
                <span className="truncate">{effectiveVoice}</span>
              </SelectItem>
            ) : null}
            <SelectSeparator />
            <SelectItem value={CUSTOM}>自定义…</SelectItem>
          </SelectContent>
        </Select>
      )}
      <IconButton
        size="sm"
        variant="ghost"
        aria-label="试听朗读音色"
        tooltip={engine === "" && !isTemplate ? "引擎解析中, 稍后再试" : "试听"}
        disabled={engine === "" && !isTemplate}
        loading={previewing}
        onClick={preview}
      >
        <Play aria-hidden />
      </IconButton>
    </SettingRow>
  );
}

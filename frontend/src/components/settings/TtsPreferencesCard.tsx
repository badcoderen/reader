import { SettingCard, SettingRow } from "@/components/ui";
import { KOKORO_NARRATOR_VOICE } from "@/lib/ttsRoles";

/** zf_017 → 女声 017 / zm_016 → 男声 016 */
export function voiceLabel(voice: string): string {
  const match = /^z([fm])_(\d+)$/.exec(voice);
  if (match === null) {
    return voice;
  }
  return `${match[1] === "f" ? "女声" : "男声"} ${match[2]}`;
}

/**
 * 「朗读」卡：只读。
 *
 * 这一版把引擎与音色的选择拿掉了 —— 引擎固定走本机 Kokoro（系统音与自定义模板已下线），
 * 音色由 ttsRoles 的类型映射统一决定（旁白一个、7 类角色各一个，按音高梯度配好）。
 * 之前几十个音色平铺在下拉里，用户既挑不动也听不出差别，最后都落回默认值。
 */
export function TtsPreferencesCard() {
  return (
    <SettingCard title="朗读" desc="本机 Kokoro 神经音色；引擎与音色已按最佳听感配好，无需再调">
      <SettingRow label="引擎" value="Kokoro 本地（中文 v1.1）" />
      <SettingRow label="旁白音色" value={voiceLabel(KOKORO_NARRATOR_VOICE)} />
      <SettingRow label="对白音色" value="按角色类型自动分配（见下方「角色音色」）" />
      <SettingRow
        label="锁屏续读"
        value="按播放后可直接锁屏；系统音源已下线，不会中途掉成机械音"
      />
    </SettingCard>
  );
}

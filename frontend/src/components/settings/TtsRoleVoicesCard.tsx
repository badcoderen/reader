import { SettingCard, SettingRow } from "@/components/ui";
import { voiceLabel } from "@/components/settings/TtsPreferencesCard";
import { KOKORO_TYPE_VOICES, ROLE_TYPES } from "@/lib/ttsRoles";

/**
 * 「角色音色」卡：只读清单。
 *
 * 7 类角色的音色在 lib/ttsRoles.ts 里一次性配好（按实测基频从高到低分配年龄段，
 * 相邻类型间隔 ≥27Hz，多角色对话才听得出换人），这里只把结果摊开给用户看，
 * 不再提供逐项下拉 —— 可调的时候反而没人调得明白，最后还是全落回默认。
 */
export function TtsRoleVoicesCard() {
  return (
    <SettingCard
      title="角色音色"
      desc="打开朗读页的「角色音色」后，对白会按说话人类型自动换声；旁白沿用全局音色"
    >
      {ROLE_TYPES.map((type) => (
        <SettingRow
          key={type.id}
          label={type.label}
          value={voiceLabel(KOKORO_TYPE_VOICES[type.id] ?? "")}
        />
      ))}
    </SettingCard>
  );
}

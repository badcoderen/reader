import assert from "node:assert/strict";
import test from "node:test";

const { KOKORO_TYPE_VOICES, voiceFitsEngine, voiceGender, voiceForSegment } = await import(
  "./ttsRoles.ts"
);

test("voiceFitsEngine: 音色命名空间按引擎区分", () => {
  // kokoro 只认音色库里的 zf_/zm_ 编号
  assert.equal(voiceFitsEngine("kokoro", "zf_001"), true);
  assert.equal(voiceFitsEngine("kokoro", "zm_009"), true);
  assert.equal(voiceFitsEngine("kokoro", "zh-CN-YunxiNeural"), false);
  // edge 反过来不认 kokoro 编号
  assert.equal(voiceFitsEngine("edge", "zh-CN-YunxiNeural"), true);
  assert.equal(voiceFitsEngine("edge", "zf_001"), false);
  // 空串 = 跟引擎默认, 永远算匹配
  assert.equal(voiceFitsEngine("kokoro", ""), true);
  // 其他引擎(腾讯/阿里/火山)音色是数字或拼音 id, 不做前缀校验
  assert.equal(voiceFitsEngine("tencent", "101050"), true);
  assert.equal(voiceFitsEngine("aliyun", "zhiqi_emo"), true);
});

const seg = (speaker: string) => ({
  id: "s0",
  paragraphKey: 0,
  text: "你来了。",
  speaker,
  confidence: 1,
});

test("voiceGender: 下拉分组按 gender / id 前缀 / 中文名三级判断", () => {
  // 网关对 kokoro 直接给 gender, 优先用它
  assert.equal(voiceGender({ id: "zf_001", name: "女声 001", gender: "female" }), "female");
  assert.equal(voiceGender({ id: "zm_009", name: "男声 009", gender: "male" }), "male");
  // 没有 gender 时按 id 前缀
  assert.equal(voiceGender({ id: "zf_003", name: "未知" }), "female");
  assert.equal(voiceGender({ id: "zm_020", name: "未知" }), "male");
  // edge 的中文别名
  assert.equal(voiceGender({ id: "zh-CN-XiaoxiaoNeural", name: "晓晓 · 女 · 暖" }), "female");
  assert.equal(voiceGender({ id: "zh-CN-YunxiNeural", name: "云希 · 男 · 叙述" }), "male");
  // 认不出的归 other, 不会被误塞进女声组
  assert.equal(voiceGender({ id: "101050", name: "智瑜" }), "other");
});

const roleTypes = { 林雷: "youngMale" };
const SEGMENT = seg("林雷");

test("voiceForSegment: 旁白走全局音色", () => {
  assert.equal(voiceForSegment(seg(""), roleTypes, {}, "zf_001", "kokoro"), "zf_001");
});

test("voiceForSegment: 用户为角色配的音色优先", () => {
  assert.equal(
    voiceForSegment(SEGMENT, roleTypes, { youngMale: "zf_005" }, "zf_001", "kokoro"),
    "zf_005",
  );
});

test("voiceForSegment: Kokoro 引擎下残留的 edge 类型音色被替换成本地音色", () => {
  // 存量用户 ttsTypeVoices 里全是 zh-CN-* —— 直接发过去网关会兜底成同一个默认音色,
  // 几个角色听起来毫无区别, 所以必须按引擎换成本地绑定
  const stale = { youngMale: "zh-CN-YunxiNeural" };
  const got = voiceForSegment(SEGMENT, roleTypes, stale, "zf_001", "kokoro");
  assert.equal(got, KOKORO_TYPE_VOICES.youngMale);
  assert.notEqual(got, "zh-CN-YunxiNeural");
});

test("voiceForSegment: edge 引擎下保留 edge 类型音色", () => {
  const cfg = { youngMale: "zh-CN-YunxiNeural" };
  assert.equal(voiceForSegment(SEGMENT, roleTypes, cfg, "zh-CN-XiaoxiaoNeural", "edge"),
    "zh-CN-YunxiNeural");
});

test("voiceForSegment: 未配类型音色时用引擎内置默认", () => {
  assert.equal(voiceForSegment(SEGMENT, roleTypes, {}, "zf_001", "kokoro"),
    KOKORO_TYPE_VOICES.youngMale);
  assert.equal(voiceForSegment(SEGMENT, roleTypes, {}, "zh-CN-XiaoxiaoNeural", "edge"),
    "zh-CN-YunxiNeural");
});

test("voiceForSegment: 角色未登记时回落旁白", () => {
  assert.equal(voiceForSegment(seg("路人甲"), roleTypes, {}, "zf_001", "kokoro"), "zf_001");
});

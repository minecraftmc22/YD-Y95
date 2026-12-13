// protocol/yd-y95.js 的自测：用模拟键盘验证帧格式、读、写、配置解码与改键。
// 运行：node protocol/test.js
'use strict';
const YdY95 = require('./yd-y95.js');
const assert = require('assert');

// 模拟键盘：按键层 + 灯效配置块；读请求按包回传，写包原样回显
const layers = [new Uint8Array(512), new Uint8Array(512), new Uint8Array(512), new Uint8Array(512)];
// 出厂默认层（部分键）
const factory = { 0: 0x29, 1: 0x35, 2: 0x2b, 3: 0x39, 9: 0x04 };
for (const [i, u] of Object.entries(factory)) layers[0][i * 4 + 3] = u;
layers[1].set([0x08, 0xff, 0x00, 0x00], 0);              // FN1: Esc = 高级功能
layers[1].set([0x02, 0x00, 0x01, 0x94], 6 * 4);          // FN1: F1 = 计算器

const store = {
  cfg: new Uint8Array(128),
  rgbTab: new Uint8Array(512),
  colorGroup: new Uint8Array(378),
};
store.cfg[10] = 11;                                      // 随波逐流
store.cfg[0x3a + 20] = 0x14;                             // 亮度 4
store.cfg[0x3b + 20] = 0x47;                             // 速度 4 + 多彩

let listeners = [];
const transport = {
  send: async (reportId, data) => {
    const f = new Uint8Array(20);
    f[0] = reportId;
    f.set(data.subarray(0, 19), 1);
    const cmd = f[1];
    if (cmd & 0x40) {
      const base = cmd & 0x3f;
      const type = (f[4] >> 4) & 0x0f;
      const block = base === 0x01 ? layers[type] : base === 0x02 ? store.colorGroup : base === 0x04 ? store.cfg : store.rgbTab;
      const n = Math.ceil(block.length / 14);
      for (let i = 0; i < n; i++) {
        const chunk = block.subarray(i * 14, Math.min(block.length, (i + 1) * 14));
        const r = new Uint8Array(20);
        r[0] = 0x13; r[1] = base | 0x40; r[2] = n; r[3] = i; r[4] = chunk.length;
        r.set(chunk, 5); r[19] = YdY95.checksum(r);
        setTimeout(() => listeners.forEach((fn) => fn({ reportId: 0x13, data: r.slice(1) })), 2 + i);
      }
    } else {
      setTimeout(() => listeners.forEach((fn) => fn({ reportId: 0x13, data: f.slice(1) })), 3);
      if (f[1] === 0x01) layers[(f[4] >> 4) & 0x0f].set(f.slice(5, 5 + (f[4] & 0x0f)), f[3] * 14);
      if (f[1] === 0x02) store.colorGroup.set(f.slice(5, 5 + (f[4] & 0x0f)), f[3] * 14);
      if (f[1] === 0x04) store.cfg.set(f.slice(5, 5 + (f[4] & 0x0f)), f[3] * 14);
    }
  },
  onInput: (cb) => { listeners.push(cb); return () => { listeners = listeners.filter((x) => x !== cb); }; },
};

async function main() {
  // 1. 帧格式：读配置块的请求帧必须和实测一致
  const req = YdY95.buildFrame(0x44, 1, 0, 0, new Uint8Array(0));
  assert.strictEqual(YdY95.hex(req), '13 44 01 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 58');
  console.log('ok : 请求帧与实测一致');

  const kb = new YdY95(transport);

  // 2. 读配置并解码
  const cfg = await kb.readConfig();
  assert.strictEqual(cfg.length, 128);
  const info = YdY95.decodeConfig(cfg);
  assert.strictEqual(info.effectName, '随波逐流');
  assert.strictEqual(info.speed, 4);
  assert.strictEqual(info.brightness, 4);
  assert.strictEqual(info.rainbow, true);
  console.log('ok : 配置解码', JSON.stringify(info));

  // 3. withConfig 改灯效 → 写回
  const next = YdY95.withConfig(cfg, { effect: '呼吸模式', speed: 2, brightness: 1, rainbow: false });
  assert.strictEqual(next[10], 2);
  const bad = await kb.writeConfig(next);
  assert.strictEqual(bad, -1);
  const back = YdY95.decodeConfig(await kb.readConfig());
  assert.strictEqual(back.effectName, '呼吸模式');
  assert.strictEqual(back.speed, 2);
  assert.strictEqual(back.brightness, 1);
  assert.strictEqual(back.rainbow, false);
  console.log('ok : 改灯效并回读', JSON.stringify(back));

  // 4. 按键层读取与改键（默认层 A=9、Delete=78 → 多媒体播放/暂停）
  const layer0 = await kb.readKeyLayer(0);
  assert.strictEqual(layer0.length, 512);
  const r = await kb.remap(0, [9, 78], 'media:00cd');
  assert.strictEqual(r.written, true);
  assert.strictEqual(r.changed.length, 2);
  assert.deepStrictEqual(Array.from(layers[0].subarray(9 * 4, 9 * 4 + 4)), [0x02, 0x00, 0x00, 0xcd]);
  assert.strictEqual(YdY95.recordLabel([2, 0, 0, 0xcd]), '多媒体 · 播放 / 暂停');
  console.log('ok : 改键', r.changed.map((c) => `${c.label}:${c.before}→${c.after}`).join('；'));

  // 5. FN1 层改键不影响默认层
  await kb.remap(1, [0], 'key:29');
  assert.deepStrictEqual(Array.from(layers[1].subarray(0, 4)), [0, 0, 0, 0x29]);
  assert.deepStrictEqual(Array.from(layers[0].subarray(0, 4)), [0, 0, 0, 0x29]);
  console.log('ok : FN1 改键与默认层互不影响');

  // 6. 单色颜色组
  const group = YdY95.colorGroupData([0xff, 0x80, 0x00]);
  assert.strictEqual(group.length, 378);
  assert.strictEqual(await kb.writeColorGroup(0, group), -1);
  assert.strictEqual(store.colorGroup[0], 0xff);
  assert.strictEqual(store.colorGroup[126], 0x80);
  assert.strictEqual(store.colorGroup[252], 0x00);
  console.log('ok : 单色颜色组');

  kb.destroy();
  console.log('全部通过');
}

main().catch((e) => { console.error('FAIL:', e); process.exit(1); });
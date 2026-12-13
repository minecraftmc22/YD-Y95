# 生成 protocol/yd-y95.js：把 data/*.json 的表嵌进协议实现，得到一个不依赖任何第三方库的单文件模块。
# 用法：python tools/gen_protocol.py
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, 'data')
OUT = os.path.join(ROOT, 'protocol', 'yd-y95.js')

effects = json.load(open(os.path.join(DATA, 'effects.json'), encoding='utf-8'))['effects']
effects = [{k: e[k] for k in ('id', 'name', 'opt', 'hw', 'random', 'hidden')} for e in effects]
keys = json.load(open(os.path.join(DATA, 'key-layout.json'), encoding='utf-8'))['keys']
keys = [[k['label'], k['x'], k['y'], k['w'], k['h'], k['vk'], k['index'], k['hidUsage']] for k in keys]
functions = json.load(open(os.path.join(DATA, 'remap-functions.json'), encoding='utf-8'))['functions']
functions = [[f['value'], f['label']] for f in functions]
fn1 = json.load(open(os.path.join(DATA, 'fn1-defaults.json'), encoding='utf-8'))['records']


def js(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(',', ':'))


TEMPLATE = r'''/* YD-Y95 / Y95 Keyboard 命令通道协议实现（传输层无关，单文件、零依赖）
 *
 * 把 transport 换成你手头的收发方式即可（WebHID / node-hid / Electron / WinUSB…）：
 *   transport.send(reportId, data)   data 是不含报告 ID 的 19 字节 Uint8Array
 *   transport.onInput(callback)      收到输入报告时回调 { reportId, data }（data 同样不含报告 ID），
 *                                    返回取消订阅的函数
 *
 * WebHID：
 *   const pick = await navigator.hid.requestDevice({ filters: [{ vendorId: 0x258a, productId: 0x0150 }] });
 *   const dev = pick[0]; await dev.open();
 *   const kb = new YdY95({
 *     send: (id, data) => dev.sendReport(id, data),
 *     onInput: (cb) => {
 *       const h = (e) => cb({ reportId: e.reportId, data: new Uint8Array(e.data.buffer || e.data) });
 *       dev.addEventListener('inputreport', h);
 *       return () => dev.removeEventListener('inputreport', h);
 *     }
 *   });
 *
 * node-hid（20 字节收发的那条接口）：
 *   const { HIDAsync } = require('node-hid');
 *   const dev = await HIDAsync.open(path);
 *   const kb = new YdY95({
 *     send: (id, data) => dev.write(Uint8Array.from([id, ...data])),
 *     onInput: (cb) => { const h = (d) => cb({ reportId: d[0], data: Uint8Array.from(d.slice(1)) });
 *                        dev.on('data', h); return () => dev.removeListener('data', h); }
 *   });
 *
 * 帧格式（20 字节）：
 *   [0x13][命令][总包数][包序号][类型<<4 | 本包长度][数据 ≤14][校验和 = 前 19 字节之和 & 0xFF]
 * 读数据块：命令置 0x40 发 1 包请求，键盘按同格式分包回传；写数据块：逐包发送，键盘逐包回显确认。
 * 键盘空闲几秒就休眠，休眠后不响应任何命令——按任意键唤醒后重试（唤醒/休眠帧：cmd 0x0A）。
 */
(function (global) {
  'use strict';

  const REPORT_ID = 0x13;
  const FRAME_LEN = 20;
  const CHUNK = 14;
  const READ_FLAG = 0x40;
  const READ_TIMEOUT_MS = 2600;     // 读整块的总时限（按键层 37 包需要宽裕一些）
  const RESEND_AFTER_MS = 350;      // 这么久没收到新包就补发读请求
  const WRITE_ACK_TIMEOUT_MS = 800;
  const WRITE_RETRIES = 3;
  const NO_REPLY = '键盘没有应答。这把键盘空闲几秒就会休眠，请按任意键唤醒后马上重试';

  const BLOCKS = {
    keys: { cmd: 0x01, size: 512, layered: true },       // 按键映射层，type = 层号 0..3
    colorGroup: { cmd: 0x02, size: 378, layered: true }, // 单色颜色组，type = 组号；126 R + 126 G + 126 B
    cfg: { cmd: 0x04, size: 128 },                       // 灯效配置块
    rgbTab: { cmd: 0x09, size: 512 },                    // 灯效调色板，每灯效 21 字节 = 7 色
  };

  /* 灯效配置块偏移：byte10 = 灯效号，byte11 = 0x20 + 颜色组号，byte9 = 高手模式标志，
     从 0x3A 起每个灯效一对字节：[亮度][速度档<<4 | 低 4 位]，低 4 位多彩开 = 7、关 = 0 */
  const CFG = { gaoshou: 9, effect: 10, group: 11, pair: 0x3a };
  const SPEED_HW = [0, 1, 2, 3, 4];
  const LIGHT_HW = [1, 5, 10, 15, 20];
  const RAINBOW_VAL = 7;

  /* 灯效表：hw = 写进配置块 byte10 的灯效号（官方 text.xml tc_kb_ledN 序号），
     opt = 参数对序号（0x3A + 2*(opt-1)）；hidden 表示官方界面不显示但固件认识 */
  const EFFECTS = __EFFECTS__;

  /* 键位表：[标签, x, y, 宽, 高, VK, 矩阵索引, HID 用量]，坐标基于 659×248 的设备图 */
  const KEYS = __KEYS__;

  /* 可改成的功能：[value, 标签]，value 编码 off / key:<HID 用量> / media:<多媒体用量> */
  const FUNCTIONS = __FUNCTIONS__;

  /* FN1 层出厂记录（来自官方 KB.ini [FN1]），键是矩阵索引 */
  const FN1_DEFAULTS = __FN1__;

  /* 默认层出厂记录（由 VK→HID 用量推导，供对照；实测值请用 readKeyLayer(0) 读取） */
  const DEFAULT_RECORDS = {};
  for (const k of KEYS) if (k[7]) DEFAULT_RECORDS[k[6]] = [0, 0, 0, k[7]];
  const LAYER_DEFAULTS = { 0: DEFAULT_RECORDS, 1: FN1_DEFAULTS };

  const LAYERS = [
    { value: 0, label: '默认层' },
    { value: 1, label: 'FN1 层' },
    { value: 2, label: 'FN2 层' },
    { value: 3, label: 'Tap 层' },
  ];

  const FUNC_LABELS = Object.fromEntries(FUNCTIONS);

  function checksum(frame) {
    let s = 0;
    for (let i = 0; i < FRAME_LEN - 1; i++) s += frame[i];
    return s & 0xff;
  }

  /** 组一帧（会写入校验和） */
  function buildFrame(cmd, total, index, type, chunk) {
    const f = new Uint8Array(FRAME_LEN);
    f[0] = REPORT_ID;
    f[1] = cmd;
    f[2] = total;
    f[3] = index;
    f[4] = ((type & 0x0f) << 4) | (chunk.length & 0x0f);
    f.set(chunk, 5);
    f[FRAME_LEN - 1] = checksum(f);
    return f;
  }

  function hex(bytes) {
    return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join(' ');
  }

  /** 4 字节记录 → off / key:xx / media:xxxx；看不懂返回 null */
  function recordValue(rec) {
    if (rec.every((b) => b === 0)) return 'off';
    if (rec[0] === 0x02 && rec[1] === 0x00) return 'media:' + (((rec[2] << 8) | rec[3]) >>> 0).toString(16).padStart(4, '0');
    if (rec[0] === 0x00 && rec[1] === 0x00 && rec[2] === 0x00) return 'key:' + rec[3].toString(16).padStart(2, '0');
    return null;
  }

  function recordLabel(rec) {
    const v = recordValue(rec);
    if (v && FUNC_LABELS[v]) return FUNC_LABELS[v];
    return '自定义 0x' + rec.map((b) => b.toString(16).padStart(2, '0')).join('').toUpperCase();
  }

  function encodeFunction(value) {
    const [kind, hexpart] = String(value || '').split(':');
    if (kind === 'off') return new Uint8Array([0, 0, 0, 0]);
    const usage = parseInt(hexpart || '', 16);
    if (!Number.isFinite(usage)) throw new Error('未知的功能：' + value);
    if (kind === 'key') return new Uint8Array([0, 0, 0, usage & 0xff]);
    if (kind === 'media') return new Uint8Array([0x02, 0x00, (usage >> 8) & 0xff, usage & 0xff]);
    throw new Error('未知的功能类型：' + kind);
  }

  const effectByHw = (hw) => EFFECTS.find((e) => e.hw === hw) || null;

  /** 读配置块 → { effectName, effectHw, effectOpt, speed, brightness, rainbow, colorGroup, gaoshou } */
  function decodeConfig(cfg) {
    const effect = effectByHw(cfg[CFG.effect]);
    const out = {
      effectHw: cfg[CFG.effect],
      effectName: effect ? effect.name : null,
      effectOpt: effect ? effect.opt : null,
      speed: null,
      brightness: null,
      rainbow: null,
      colorGroup: (cfg[CFG.group] & 0x0f),
      gaoshou: cfg[CFG.gaoshou] === 1,
    };
    if (effect) {
      const i = CFG.pair + 2 * (effect.opt - 1);
      const light = LIGHT_HW.indexOf(cfg[i]);
      out.brightness = light < 0 ? cfg[i] : light;
      out.speed = cfg[i + 1] >> 4;
      out.rainbow = (cfg[i + 1] & 0x0f) === RAINBOW_VAL;
    }
    return out;
  }

  /** 在读到的配置块上改灯效 / 速度 / 亮度 / 多彩，返回新的 128 字节块（不改原数组） */
  function withConfig(cfg, opts = {}) {
    const next = Uint8Array.from(cfg);
    let effect = effectByHw(next[CFG.effect]);
    if (opts.effect != null) {
      const target = typeof opts.effect === 'number' ? effectByHw(opts.effect)
        : (EFFECTS.find((e) => e.id === opts.effect) || EFFECTS.find((e) => e.name === opts.effect));
      if (!target) throw new Error('未知的灯效：' + opts.effect);
      next[CFG.effect] = target.hw;
      next[CFG.gaoshou] = 0;
      effect = target;
    }
    if (effect && effect.opt <= 19) {
      const i = CFG.pair + 2 * (effect.opt - 1);
      if (opts.speed != null) {
        const n = Number(opts.speed);
        if (!Number.isInteger(n) || n < 0 || n > 4) throw new Error('速度档应为 0–4');
        next[i + 1] = (next[i + 1] & 0x0f) | (SPEED_HW[n] << 4);
      }
      if (opts.brightness != null) {
        const n = Number(opts.brightness);
        if (!Number.isInteger(n) || n < 0 || n > 4) throw new Error('亮度档应为 0–4');
        next[i] = LIGHT_HW[n];
      }
      if (opts.rainbow != null) {
        next[i + 1] = opts.rainbow ? (next[i + 1] & 0xf0) | RAINBOW_VAL : (next[i + 1] & 0xf0);
      }
    }
    return next;
  }

  /** 单色颜色组数据：126 颗灯的 R、G、B 三个平面 */
  function colorGroupData(rgb) {
    const [r, g, b] = rgb;
    const data = new Uint8Array(126 * 3);
    data.fill(r, 0, 126);
    data.fill(g, 126, 252);
    data.fill(b, 252);
    return data;
  }

  class YdY95 {
    constructor(transport) {
      if (!transport || typeof transport.send !== 'function' || typeof transport.onInput !== 'function') {
        throw new Error('transport 需要 send(reportId, data) 和 onInput(callback)');
      }
      this.transport = transport;
      this.waiters = [];
      this._off = transport.onInput((packet) => this._dispatch(packet));
    }

    destroy() {
      if (typeof this._off === 'function') this._off();
      this._off = null;
      this.waiters.length = 0;
    }

    _dispatch(packet) {
      if (!packet || !packet.data) return;
      const frame = new Uint8Array(FRAME_LEN);
      frame[0] = packet.reportId != null ? packet.reportId : REPORT_ID;
      frame.set(packet.data.subarray(0, FRAME_LEN - 1), 1);
      const w = this.waiters.shift();
      if (w) w(frame);
    }

    _waitFrame(ms) {
      return new Promise((resolve) => {
        let done = false;
        const waiter = (frame) => { if (!done) { done = true; clearTimeout(timer); resolve(frame); } };
        const timer = setTimeout(() => {
          if (done) return;
          done = true;
          const i = this.waiters.indexOf(waiter);
          if (i >= 0) this.waiters.splice(i, 1);
          resolve(null);
        }, ms);
        this.waiters.push(waiter);
      });
    }

    async _sendFrame(frame) {
      await this.transport.send(frame[0], frame.subarray(1));
    }

    _blockSpec(block) {
      if (typeof block === 'string') {
        const b = BLOCKS[block];
        if (!b) throw new Error('未知的数据块：' + block);
        return b;
      }
      return block;
    }

    /** 读一个数据块（cmd 为写入命令号，读时自动置 0x40），键盘不应答返回 null */
    async readBlock(block, type = 0) {
      const spec = this._blockSpec(block);
      const cmd = spec.cmd;
      for (let attempt = 0; attempt < 2; attempt++) {
        while (await this._waitFrame(0)) { /* 清掉旧回包 */ }
        const parts = [];
        let total = -1;
        let got = 0;
        let nextRequest = 0;
        const started = Date.now();
        while (Date.now() - started < READ_TIMEOUT_MS) {
          const now = Date.now() - started;
          if (now >= nextRequest) {
            await this._sendFrame(buildFrame(READ_FLAG | cmd, 1, 0, type, new Uint8Array(0)));
            nextRequest = now + RESEND_AFTER_MS;
          }
          const f = await this._waitFrame(120);
          if (!f) continue;
          if ((f[1] & 0x7f) !== (READ_FLAG | cmd) || (f[1] & 0x80)) continue;
          if (total < 0) total = f[2] & 0x7f;
          const idx = f[3];
          const len = f[4] & 0x0f;
          if (idx >= total || parts[idx]) continue;
          parts[idx] = f.slice(5, 5 + len);
          nextRequest = (Date.now() - started) + RESEND_AFTER_MS;
          if (++got === total) {
            const out = new Uint8Array(parts.reduce((s, p) => s + p.length, 0));
            parts.reduce((o, p) => (out.set(p, o), o + p.length), 0);
            return out;
          }
        }
      }
      return null;
    }

    /** 写一个数据块，逐包等待键盘回显；返回未确认的包号，-1 表示全部确认 */
    async writeBlock(block, type = 0, data) {
      const spec = this._blockSpec(block);
      if (data.length !== spec.size) throw new Error(`${spec.cmd.toString(16)} 块应为 ${spec.size} 字节，实际 ${data.length}`);
      const total = Math.ceil(data.length / CHUNK);
      for (let i = 0; i < total; i++) {
        const chunk = data.subarray(i * CHUNK, Math.min(data.length, (i + 1) * CHUNK));
        const frame = buildFrame(spec.cmd, total, i, type, chunk);
        let ok = false;
        for (let t = 0; t < WRITE_RETRIES && !ok; t++) {
          await new Promise((r) => setTimeout(r, 15));
          await this._sendFrame(frame);
          const deadline = Date.now() + WRITE_ACK_TIMEOUT_MS;
          while (!ok && Date.now() < deadline) {
            const r = await this._waitFrame(Math.max(1, deadline - Date.now()));
            if (!r) break;
            ok = (r[1] & 0x7f) === spec.cmd && r[3] === i;
          }
        }
        if (!ok) return i;
      }
      return -1;
    }

    /* ---- 具体块的操作 ---- */
    readConfig() { return this.readBlock('cfg'); }
    writeConfig(cfg) { return this.writeBlock('cfg', 0, cfg); }
    readKeyLayer(layer) { return this.readBlock('keys', layer); }
    writeKeyLayer(layer, data) { return this.writeBlock('keys', layer, data); }
    readColorGroup(group) { return this.readBlock('colorGroup', group); }
    writeColorGroup(group, data) { return this.writeBlock('colorGroup', group, data); }
    readRgbTab() { return this.readBlock('rgbTab'); }
    writeRgbTab(data) { return this.writeBlock('rgbTab', 0, data); }

    /** 改键：把某层里 indices 这些键改成 funcValue（key:xx / media:xxxx / off）。
        返回 { layer, changed:[{index,label,before,after}], written }，不自动备份，备份请先 readKeyLayer */
    async remap(layer, indices, funcValue) {
      const rec = encodeFunction(funcValue);
      const layerData = await this.readKeyLayer(layer);
      if (!layerData) throw new Error(NO_REPLY);
      const byIndex = new Map(KEYS.map((k) => [k[6], k[0]]));
      const next = Uint8Array.from(layerData);
      const changed = [];
      for (const idx of indices) {
        if (!byIndex.has(idx)) throw new Error('键盘上没有索引为 ' + idx + ' 的键');
        const before = Array.from(next.subarray(idx * 4, idx * 4 + 4));
        if (before.every((b, i) => b === rec[i])) continue;
        next.set(rec, idx * 4);
        changed.push({ index: idx, label: byIndex.get(idx), before: recordLabel(before), after: recordLabel(rec) });
      }
      if (!changed.length) return { layer, changed, written: false };
      const bad = await this.writeKeyLayer(layer, next);
      if (bad >= 0) throw new Error('第 ' + bad + ' 包没有回显，写入未完成');
      const back = await this.readKeyLayer(layer);
      const failed = indices.filter((idx) => !Array.from(back.subarray(idx * 4, idx * 4 + 4)).every((b, i) => b === rec[i]));
      if (failed.length) throw new Error('写入后回读不一致：' + failed.join(', '));
      return { layer, changed, written: true };
    }
  }

  /* 静态工具 */
  YdY95.REPORT_ID = REPORT_ID;
  YdY95.BLOCKS = BLOCKS;
  YdY95.CFG = CFG;
  YdY95.EFFECTS = EFFECTS;
  YdY95.KEYS = KEYS;
  YdY95.FUNCTIONS = FUNCTIONS;
  YdY95.LAYERS = LAYERS;
  YdY95.DEFAULT_RECORDS = DEFAULT_RECORDS;
  YdY95.FN1_DEFAULTS = FN1_DEFAULTS;
  YdY95.buildFrame = buildFrame;
  YdY95.checksum = checksum;
  YdY95.hex = hex;
  YdY95.decodeConfig = decodeConfig;
  YdY95.withConfig = withConfig;
  YdY95.colorGroupData = colorGroupData;
  YdY95.encodeFunction = encodeFunction;
  YdY95.decodeRecord = (rec) => recordValue(rec);
  YdY95.recordLabel = recordLabel;
  YdY95.effectByHw = effectByHw;
  YdY95.NO_REPLY = NO_REPLY;

  if (typeof module !== 'undefined' && module.exports) module.exports = YdY95;
  global.YdY95 = YdY95;
})(typeof window !== 'undefined' ? window : globalThis);
'''

js = TEMPLATE.replace('__EFFECTS__', js(effects)) \
             .replace('__KEYS__', js(keys)) \
             .replace('__FUNCTIONS__', js(functions)) \
             .replace('__FN1__', js({k: v for k, v in fn1.items()}))

open(OUT, 'w', encoding='utf-8').write(js)
print('written', OUT, len(js), 'chars')
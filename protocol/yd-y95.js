/* YD-Y95 / Y95 Keyboard 命令通道协议实现（传输层无关，单文件、零依赖）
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
  const EFFECTS = [{"id":"led1","name":"常亮模式","opt":1,"hw":1,"random":true,"hidden":false},{"id":"led2","name":"呼吸模式","opt":2,"hw":2,"random":true,"hidden":false},{"id":"led3","name":"梦幻彩虹","opt":3,"hw":3,"random":false,"hidden":false},{"id":"led4","name":"一触即发","opt":4,"hw":4,"random":true,"hidden":false},{"id":"led5","name":"雨中漫步","opt":5,"hw":5,"random":true,"hidden":false},{"id":"led6","name":"彩虹轮盘","opt":6,"hw":6,"random":true,"hidden":true},{"id":"led7","name":"涟漪扩散","opt":7,"hw":7,"random":true,"hidden":false},{"id":"led8","name":"繁星点点","opt":8,"hw":8,"random":true,"hidden":false},{"id":"led9","name":"踏雪无痕","opt":9,"hw":9,"random":true,"hidden":false},{"id":"led10","name":"川流不息","opt":10,"hw":10,"random":true,"hidden":false},{"id":"led11","name":"随波逐流","opt":11,"hw":11,"random":true,"hidden":false},{"id":"led12","name":"如影随形","opt":12,"hw":12,"random":true,"hidden":false},{"id":"led13","name":"正弦光波","opt":13,"hw":13,"random":true,"hidden":false},{"id":"led14","name":"左右扫描","opt":14,"hw":14,"random":true,"hidden":true},{"id":"led15","name":"旋转风车","opt":15,"hw":15,"random":false,"hidden":false},{"id":"led16","name":"七彩瀑布","opt":16,"hw":16,"random":false,"hidden":false},{"id":"led17","name":"花开富贵","opt":17,"hw":17,"random":false,"hidden":false},{"id":"led18","name":"旋转风暴","opt":18,"hw":18,"random":true,"hidden":true},{"id":"led19","name":"自定义模式","opt":19,"hw":21,"random":false,"hidden":false},{"id":"led20","name":"关闭","opt":20,"hw":0,"random":false,"hidden":false}];

  /* 键位表：[标签, x, y, 宽, 高, VK, 矩阵索引, HID 用量]，坐标基于 659×248 的设备图 */
  const KEYS = [["Esc",20,21,31,32,27,0,41],["`",19,60,31,32,192,1,53],["Tab",19,92,47,32,9,2,43],["CapsLock",19,124,55,32,20,3,57],["LShift",19,156,71,32,160,4,225],["LCtrl",19,188,39,32,162,5,224],["F1",59,21,31,32,112,6,58],["1",52,60,31,32,49,7,30],["Q",68,92,31,32,81,8,20],["A",76,124,31,32,65,9,4],["LWin",59,188,39,32,91,11,227],["F2",92,21,31,32,113,12,59],["2",84,60,31,32,50,13,31],["W",100,92,31,32,87,14,26],["S",108,124,31,32,83,15,22],["Z",92,156,31,32,90,16,29],["LAlt",98,188,39,32,164,17,226],["F3",123,21,31,32,114,18,60],["3",116,60,31,32,51,19,32],["E",132,92,31,32,69,20,8],["D",140,124,31,32,68,21,7],["X",124,156,31,32,88,22,27],["F4",156,21,31,32,115,24,61],["4",147,60,31,32,52,25,33],["R",164,92,31,32,82,26,21],["F",172,124,31,32,70,27,9],["C",156,156,31,32,67,28,6],["F5",196,21,31,32,116,30,62],["5",179,60,31,32,53,31,34],["T",196,92,31,32,84,32,23],["G",204,124,31,32,71,33,10],["V",188,156,31,32,86,34,25],["Space",138,188,201,32,32,35,44],["F6",228,21,31,32,117,36,63],["6",211,60,31,32,54,37,35],["Y",228,92,31,32,89,38,28],["H",236,124,31,32,72,39,11],["B",220,156,31,32,66,40,5],["F7",259,21,31,32,118,42,64],["7",244,60,31,32,55,43,36],["U",260,92,31,32,85,44,24],["J",268,124,31,32,74,45,13],["N",252,156,31,32,78,46,17],["F8",292,21,31,32,119,48,65],["8",276,60,31,32,56,49,37],["I",292,92,31,32,73,50,12],["K",300,124,31,32,75,51,14],["M",284,156,31,32,77,52,16],["RAlt",340,188,31,32,165,53,230],["F9",332,21,31,32,120,54,66],["9",308,60,31,32,57,55,38],["O",324,92,31,32,79,56,18],["L",332,124,31,32,76,57,15],[",",316,156,31,32,188,58,54],["FN",372,188,31,32,250,59,null],["F10",363,21,31,32,121,60,67],["0",339,60,31,32,48,61,39],["P",356,92,31,32,80,62,19],[";",364,124,31,32,186,63,51],[".",348,156,31,32,190,64,55],["RCtrl",404,188,31,32,163,65,228],["F11",396,21,31,32,122,66,68],["-",372,60,31,32,189,67,45],["[",388,92,31,32,219,68,47],["'",396,124,31,32,222,69,52],["/",380,156,31,32,191,70,56],["F12",428,21,31,32,123,72,69],["=",404,60,31,32,187,73,46],["]",420,92,31,32,221,74,48],["Delete",468,21,31,32,46,78,76],["Backspace",436,60,63,32,8,79,42],["\\",452,92,47,32,220,80,49],["Enter",427,124,72,32,13,81,40],["RShift",412,156,55,32,161,82,229],["Left",443,194,31,32,37,83,80],["Up",475,162,31,32,38,88,82],["Down",475,194,31,32,40,89,81],["NumLock",513,60,31,32,144,91,83],["Num7",513,92,31,32,103,92,95],["Num4",513,124,31,32,100,93,92],["Num1",513,156,31,32,97,94,89],["Right",507,194,31,32,39,95,79],["Num /",545,60,31,32,111,97,84],["Num8",545,92,31,32,104,98,96],["Num5",545,124,31,32,101,99,93],["Num2",545,156,31,32,98,100,90],["Num0",545,188,31,32,96,101,98],["Num*",577,60,31,32,106,103,85],["Num9",577,92,31,32,105,104,97],["Num6",577,124,31,32,102,105,94],["Num3",577,156,31,32,99,106,91],["Num .",577,188,31,32,110,107,99],["Num-",609,60,31,32,109,109,86],["Num+",609,92,31,64,107,110,87],["Enter",609,156,31,63,253,112,88]];

  /* 可改成的功能：[value, 标签]，value 编码 off / key:<HID 用量> / media:<多媒体用量> */
  const FUNCTIONS = [["off","禁用（不发送任何按键）"],["key:28","键盘 · Enter 回车"],["key:29","键盘 · Esc"],["key:2b","键盘 · Tab"],["key:2c","键盘 · Space 空格"],["key:2a","键盘 · Backspace 退格"],["key:4c","键盘 · Delete"],["key:49","键盘 · Insert"],["key:4a","键盘 · Home"],["key:4d","键盘 · End"],["key:4b","键盘 · Page Up"],["key:4e","键盘 · Page Down"],["key:50","键盘 · 方向键 ←"],["key:52","键盘 · 方向键 ↑"],["key:51","键盘 · 方向键 ↓"],["key:4f","键盘 · 方向键 →"],["key:39","键盘 · Caps Lock"],["key:46","键盘 · Print Screen"],["key:47","键盘 · Scroll Lock"],["key:48","键盘 · Pause"],["key:04","键盘 · A"],["key:05","键盘 · B"],["key:06","键盘 · C"],["key:07","键盘 · D"],["key:08","键盘 · E"],["key:09","键盘 · F"],["key:0a","键盘 · G"],["key:0b","键盘 · H"],["key:0c","键盘 · I"],["key:0d","键盘 · J"],["key:0e","键盘 · K"],["key:0f","键盘 · L"],["key:10","键盘 · M"],["key:11","键盘 · N"],["key:12","键盘 · O"],["key:13","键盘 · P"],["key:14","键盘 · Q"],["key:15","键盘 · R"],["key:16","键盘 · S"],["key:17","键盘 · T"],["key:18","键盘 · U"],["key:19","键盘 · V"],["key:1a","键盘 · W"],["key:1b","键盘 · X"],["key:1c","键盘 · Y"],["key:1d","键盘 · Z"],["key:1e","键盘 · 1"],["key:1f","键盘 · 2"],["key:20","键盘 · 3"],["key:21","键盘 · 4"],["key:22","键盘 · 5"],["key:23","键盘 · 6"],["key:24","键盘 · 7"],["key:25","键盘 · 8"],["key:26","键盘 · 9"],["key:27","键盘 · 0"],["key:3a","键盘 · F1"],["key:3b","键盘 · F2"],["key:3c","键盘 · F3"],["key:3d","键盘 · F4"],["key:3e","键盘 · F5"],["key:3f","键盘 · F6"],["key:40","键盘 · F7"],["key:41","键盘 · F8"],["key:42","键盘 · F9"],["key:43","键盘 · F10"],["key:44","键盘 · F11"],["key:45","键盘 · F12"],["key:2d","键盘 · - _"],["key:2e","键盘 · = +"],["key:2f","键盘 · [ {"],["key:30","键盘 · ] }"],["key:31","键盘 · \\ |"],["key:33","键盘 · ; :"],["key:34","键盘 · ' \""],["key:35","键盘 · ` ~"],["key:36","键盘 · , <"],["key:37","键盘 · . >"],["key:38","键盘 · / ?"],["key:59","小键盘 · 1"],["key:5a","小键盘 · 2"],["key:5b","小键盘 · 3"],["key:5c","小键盘 · 4"],["key:5d","小键盘 · 5"],["key:5e","小键盘 · 6"],["key:5f","小键盘 · 7"],["key:60","小键盘 · 8"],["key:61","小键盘 · 9"],["key:62","小键盘 · 0"],["key:54","小键盘 · /"],["key:55","小键盘 · *"],["key:56","小键盘 · -"],["key:57","小键盘 · +"],["key:58","小键盘 · Enter"],["key:63","小键盘 · ."],["media:00cd","多媒体 · 播放 / 暂停"],["media:00b5","多媒体 · 下一曲"],["media:00b6","多媒体 · 上一曲"],["media:00b7","多媒体 · 停止"],["media:00e2","多媒体 · 静音"],["media:00e9","多媒体 · 音量 +"],["media:00ea","多媒体 · 音量 -"],["media:006f","多媒体 · 亮度 +"],["media:0070","多媒体 · 亮度 -"],["media:0223","多媒体 · 浏览器主页"],["media:018a","多媒体 · 邮件"],["media:0192","多媒体 · 计算器"],["media:0221","多媒体 · 搜索"],["media:0194","多媒体 · 我的电脑"],["media:0224","多媒体 · 浏览器后退"],["media:0225","多媒体 · 浏览器前进"]];

  /* FN1 层出厂记录（来自官方 KB.ini [FN1]），键是矩阵索引 */
  const FN1_DEFAULTS = {"0":[8,255,0,0],"6":[2,0,1,148],"12":[2,0,1,138],"18":[2,0,2,35],"24":[2,0,2,33],"30":[2,0,2,39],"36":[2,0,1,131],"42":[2,0,0,182],"48":[2,0,0,205],"54":[2,0,0,181],"60":[2,0,0,226],"66":[2,0,0,234],"72":[2,0,0,233],"78":[8,2,0,0],"7":[8,9,19,0],"55":[0,0,0,70],"61":[0,0,0,71],"67":[0,0,0,72],"2":[7,0,0,14],"8":[7,0,0,5],"14":[7,0,0,6],"20":[7,0,0,7],"26":[7,0,0,8],"80":[8,0,0,0],"33":[7,0,0,10],"63":[0,0,0,74],"64":[0,0,0,77],"88":[8,3,1,0],"11":[7,0,0,1],"65":[8,7,0,0],"83":[8,4,2,0],"89":[8,3,2,0],"95":[8,4,1,0]};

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

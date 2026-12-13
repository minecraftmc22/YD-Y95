# 从官方软件目录生成结构化数据（effects / key-layout / fn1-defaults / remap-functions / default-layer.bin）
#
# 用法（路径按本机安装位置调整）：
#   python tools/gen_data.py "C:\Program Files (x86)\Y95 Keyboard"
#
# 只读取官方软件的文本/ini 文件，不复制任何官方二进制：
#   Dev/kb/Screen/KB.ini   [KEY] 键帽矩形 + VK + 矩阵索引；[FN1] FN1 层功能
#   Text/sc/text.xml       灯效名称（tc_kb_ledN）
# 输出到 ../data
import json
import os
import re
import sys

VENDOR = sys.argv[1] if len(sys.argv) > 1 else r'C:\Program Files (x86)\Y95 Keyboard'
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data')
KB = os.path.join(VENDOR, 'Dev', 'kb', 'Screen', 'KB.ini')
TEXT = os.path.join(VENDOR, 'Text', 'sc', 'text.xml')


def read_text(path):
    raw = open(path, 'rb').read()
    if raw[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return raw.decode('utf-16')
    for enc in ('utf-8', 'gb18030'):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode('latin1')


def parse_ini(text):
    sections = {}
    sec = None
    for line in text.splitlines():
        s = line.strip()
        if s.startswith('['):
            sec = s.strip('[]')
            sections.setdefault(sec, [])
            continue
        if sec is None or not s or s.startswith(';') or '=' not in s:
            continue
        k, v = s.split('=', 1)
        sections[sec].append((k.strip(), v.strip(), line))
    return sections


# VK → HID 键盘用量（Keyboard/Keypad 页 0x07）
VK_TO_USAGE = {
    0x1b: 0x29, 0x70: 0x3a, 0x71: 0x3b, 0x72: 0x3c, 0x73: 0x3d, 0x74: 0x3e, 0x75: 0x3f,
    0x76: 0x40, 0x77: 0x41, 0x78: 0x42, 0x79: 0x43, 0x7a: 0x44, 0x7b: 0x45,
    0xc0: 0x35, 0x31: 0x1e, 0x32: 0x1f, 0x33: 0x20, 0x34: 0x21, 0x35: 0x22,
    0x36: 0x23, 0x37: 0x24, 0x38: 0x25, 0x39: 0x26, 0x30: 0x27, 0xbd: 0x2d, 0xbb: 0x2e,
    0x08: 0x2a, 0x09: 0x2b, 0x51: 0x14, 0x57: 0x1a, 0x45: 0x08, 0x52: 0x15, 0x54: 0x17,
    0x59: 0x1c, 0x55: 0x18, 0x49: 0x0c, 0x4f: 0x12, 0x50: 0x13,
    0xdb: 0x2f, 0xdd: 0x30, 0xdc: 0x31, 0x14: 0x39,
    0x41: 0x04, 0x53: 0x16, 0x44: 0x07, 0x46: 0x09, 0x47: 0x0a, 0x48: 0x0b,
    0x4a: 0x0d, 0x4b: 0x0e, 0x4c: 0x0f, 0xba: 0x33, 0xde: 0x34, 0x0d: 0x28,
    0xa0: 0xe1, 0x5a: 0x1d, 0x58: 0x1b, 0x43: 0x06, 0x56: 0x19, 0x42: 0x05,
    0x4e: 0x11, 0x4d: 0x10, 0xbc: 0x36, 0xbe: 0x37, 0xbf: 0x38, 0xa1: 0xe5, 0x26: 0x52,
    0xa2: 0xe0, 0x5b: 0xe3, 0xa4: 0xe2, 0x20: 0x2c, 0xa3: 0xe4,
    0x25: 0x50, 0x28: 0x51, 0x27: 0x4f, 0xa5: 0xe6, 0x2e: 0x4c,
    0x90: 0x53, 0x60: 0x62, 0x61: 0x59, 0x62: 0x5a, 0x63: 0x5b, 0x64: 0x5c,
    0x65: 0x5d, 0x66: 0x5e, 0x67: 0x5f, 0x68: 0x60, 0x69: 0x61,
    0x6a: 0x55, 0x6b: 0x57, 0x6d: 0x56, 0x6e: 0x63, 0x6f: 0x54, 0xfd: 0x58,
}

# 可改成的功能，value 编码：off / key:<HID 用量> / media:<多媒体用量>
REMAP_FUNCS = [
    ('off', '禁用（不发送任何按键）'),
    ('key:28', '键盘 · Enter 回车'), ('key:29', '键盘 · Esc'), ('key:2b', '键盘 · Tab'),
    ('key:2c', '键盘 · Space 空格'), ('key:2a', '键盘 · Backspace 退格'),
    ('key:4c', '键盘 · Delete'), ('key:49', '键盘 · Insert'), ('key:4a', '键盘 · Home'),
    ('key:4d', '键盘 · End'), ('key:4b', '键盘 · Page Up'), ('key:4e', '键盘 · Page Down'),
    ('key:50', '键盘 · 方向键 ←'), ('key:52', '键盘 · 方向键 ↑'),
    ('key:51', '键盘 · 方向键 ↓'), ('key:4f', '键盘 · 方向键 →'),
    ('key:39', '键盘 · Caps Lock'), ('key:46', '键盘 · Print Screen'),
    ('key:47', '键盘 · Scroll Lock'), ('key:48', '键盘 · Pause'),
    ('key:04', '键盘 · A'), ('key:05', '键盘 · B'), ('key:06', '键盘 · C'), ('key:07', '键盘 · D'),
    ('key:08', '键盘 · E'), ('key:09', '键盘 · F'), ('key:0a', '键盘 · G'), ('key:0b', '键盘 · H'),
    ('key:0c', '键盘 · I'), ('key:0d', '键盘 · J'), ('key:0e', '键盘 · K'), ('key:0f', '键盘 · L'),
    ('key:10', '键盘 · M'), ('key:11', '键盘 · N'), ('key:12', '键盘 · O'), ('key:13', '键盘 · P'),
    ('key:14', '键盘 · Q'), ('key:15', '键盘 · R'), ('key:16', '键盘 · S'), ('key:17', '键盘 · T'),
    ('key:18', '键盘 · U'), ('key:19', '键盘 · V'), ('key:1a', '键盘 · W'), ('key:1b', '键盘 · X'),
    ('key:1c', '键盘 · Y'), ('key:1d', '键盘 · Z'),
    ('key:1e', '键盘 · 1'), ('key:1f', '键盘 · 2'), ('key:20', '键盘 · 3'), ('key:21', '键盘 · 4'),
    ('key:22', '键盘 · 5'), ('key:23', '键盘 · 6'), ('key:24', '键盘 · 7'), ('key:25', '键盘 · 8'),
    ('key:26', '键盘 · 9'), ('key:27', '键盘 · 0'),
    ('key:3a', '键盘 · F1'), ('key:3b', '键盘 · F2'), ('key:3c', '键盘 · F3'), ('key:3d', '键盘 · F4'),
    ('key:3e', '键盘 · F5'), ('key:3f', '键盘 · F6'), ('key:40', '键盘 · F7'), ('key:41', '键盘 · F8'),
    ('key:42', '键盘 · F9'), ('key:43', '键盘 · F10'), ('key:44', '键盘 · F11'), ('key:45', '键盘 · F12'),
    ('key:2d', '键盘 · - _'), ('key:2e', '键盘 · = +'), ('key:2f', '键盘 · [ {'), ('key:30', '键盘 · ] }'),
    ('key:31', '键盘 · \\ |'), ('key:33', '键盘 · ; :'), ('key:34', "键盘 · ' \""), ('key:35', '键盘 · ` ~'),
    ('key:36', '键盘 · , <'), ('key:37', '键盘 · . >'), ('key:38', '键盘 · / ?'),
    ('key:59', '小键盘 · 1'), ('key:5a', '小键盘 · 2'), ('key:5b', '小键盘 · 3'), ('key:5c', '小键盘 · 4'),
    ('key:5d', '小键盘 · 5'), ('key:5e', '小键盘 · 6'), ('key:5f', '小键盘 · 7'), ('key:60', '小键盘 · 8'),
    ('key:61', '小键盘 · 9'), ('key:62', '小键盘 · 0'), ('key:54', '小键盘 · /'), ('key:55', '小键盘 · *'),
    ('key:56', '小键盘 · -'), ('key:57', '小键盘 · +'), ('key:58', '小键盘 · Enter'), ('key:63', '小键盘 · .'),
    ('media:00cd', '多媒体 · 播放 / 暂停'), ('media:00b5', '多媒体 · 下一曲'),
    ('media:00b6', '多媒体 · 上一曲'), ('media:00b7', '多媒体 · 停止'),
    ('media:00e2', '多媒体 · 静音'), ('media:00e9', '多媒体 · 音量 +'), ('media:00ea', '多媒体 · 音量 -'),
    ('media:006f', '多媒体 · 亮度 +'), ('media:0070', '多媒体 · 亮度 -'),
    ('media:0223', '多媒体 · 浏览器主页'), ('media:018a', '多媒体 · 邮件'),
    ('media:0192', '多媒体 · 计算器'), ('media:0221', '多媒体 · 搜索'),
    ('media:0194', '多媒体 · 我的电脑'), ('media:0224', '多媒体 · 浏览器后退'),
    ('media:0225', '多媒体 · 浏览器前进'),
]


def func_bytes(value):
    kind, _, hexpart = value.partition(':')
    if kind == 'off':
        return [0, 0, 0, 0]
    usage = int(hexpart, 16)
    if kind == 'key':
        return [0, 0, 0, usage & 0xff]
    if kind == 'media':
        return [0x02, 0x00, (usage >> 8) & 0xff, usage & 0xff]
    raise ValueError(value)


def main():
    os.makedirs(OUT, exist_ok=True)
    ini = parse_ini(read_text(KB))
    text = read_text(TEXT)

    # ---- 键位表 ----
    keys = []
    k_index = {}
    for k, v, _ in ini.get('KEY', []):
        m = re.match(r'^(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(-?\d+)\s*,\s*(0x[0-9a-fA-F]+)\s*,\s*(0x[0-9a-fA-F]+)\s*,\s*(0x[0-9a-fA-F]+)\s*,\s*(\d+)$', v)
        if not m:
            continue
        x1, y1, x2, y2 = map(int, m.groups()[0:4])
        typ = int(m.group(5), 16)
        vk = int(m.group(6), 16)
        idx = int(m.group(8))
        if typ != 2:
            continue
        label = ''
        # 标签在上一行的注释里，parse_ini 保留原始行顺序，这里重新扫一遍取注释
        keys.append({'label': '', 'x': x1, 'y': y1, 'w': x2 - x1 + 1, 'h': y2 - y1 + 1, 'vk': vk, 'index': idx,
                     'hidUsage': VK_TO_USAGE.get(vk)})
        k_index[k] = idx
    # 取注释作为标签
    cur = None
    labels = {}
    for line in read_text(KB).splitlines():
        s = line.strip()
        if s.startswith(';'):
            cur = s[1:].strip()
        elif s.startswith('K') and '=' in s and cur:
            labels[s.split('=', 1)[0].strip()] = cur
            cur = None
    ki = 0
    for k, v, _ in ini.get('KEY', []):
        if k in labels and ki < len(keys):
            keys[ki]['label'] = labels[k]
            ki += 1
    keys.sort(key=lambda x: x['index'])
    key_layout = {
        'source': '官方 KB.ini [KEY] 段（键帽矩形、VK、按键映射层索引）',
        'image': {'file': '../vendor-derived/keyboard.png', 'width': 659, 'height': 248},
        'keys': keys,
    }
    json.dump(key_layout, open(os.path.join(OUT, 'key-layout.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=2)

    # ---- 默认层（由 VK→HID 推导，供对照；实测请用 tools/yd-y95.ps1 -Mode read -Block keys）----
    layer = bytearray(512)
    for key in keys:
        if key['hidUsage']:
            layer[key['index'] * 4 + 3] = key['hidUsage']
    open(os.path.join(OUT, 'default-layer.bin'), 'wb').write(layer)

    # ---- FN1 层出厂功能 ----
    fn1 = {}
    for k, v, _ in ini.get('FN1', []):
        idx = k_index.get(k)
        m = re.match(r'^(0x[0-9a-fA-F]+)\s*,\s*(0x[0-9a-fA-F]+)\s*,\s*(0x[0-9a-fA-F]+)$', v)
        if idx is None or not m:
            continue
        raw = int(m.group(3), 16)
        fn1[str(idx)] = [(raw >> 24) & 0xff, (raw >> 16) & 0xff, (raw >> 8) & 0xff, raw & 0xff]
    json.dump({'source': '官方 KB.ini [FN1] 段（矩阵索引 → 4 字节记录）', 'records': fn1},
              open(os.path.join(OUT, 'fn1-defaults.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=2)

    # ---- 灯效表 ----
    # LedOpt 在 [OPT] 之外按行解析（键名形如 LedOpt1=1,1,0,1,0,1,1）
    ledopt = {}
    for line in read_text(KB).splitlines():
        m = re.match(r'\s*LedOpt(\d+)\s*=\s*([-\d,\s]+)', line)
        if m:
            n = int(m.group(1))
            ledopt[n] = [int(x) for x in m.group(2).split(',') if x.strip() != '']
    names = {}
    for m in re.finditer(r'<tc_kb_led(\d+)>([^<]+)</tc_kb_led\d+>', text):
        names[int(m.group(1))] = m.group(2).strip()
    hidden = {6, 14, 18}
    effects = []
    for n in sorted(names):
        vals = ledopt.get(n)
        if not vals or n > 20:
            continue
        effects.append({
            'id': 'led%d' % n,
            'name': names[n],
            'opt': n,
            'hw': vals[0],
            'vendorEffectId': vals[1] if len(vals) > 1 else None,
            'speed': bool(vals[2]),
            'light': bool(vals[3]),
            'direction': bool(vals[4]),
            'random': bool(vals[5]),
            'color': bool(vals[6]),
            'hidden': n in hidden,
            'ledOptRaw': vals,
        })
    json.dump({'source': '官方 text.xml 名称 + KB.ini LedOpt 表（首列 = 写入配置块的灯效号）', 'effects': effects},
              open(os.path.join(OUT, 'effects.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=2)

    # ---- 改键功能表 ----
    funcs = [{'value': v, 'label': l, 'bytes': func_bytes(v)} for v, l in REMAP_FUNCS]
    json.dump({'source': '官方 [FN1] 段与实测归纳的 4 字节记录编码', 'functions': funcs},
              open(os.path.join(OUT, 'remap-functions.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=2)

    print('生成完成：')
    for f in ('effects.json', 'key-layout.json', 'fn1-defaults.json', 'remap-functions.json', 'default-layer.bin'):
        p = os.path.join(OUT, f)
        print('  %-24s %6d 字节' % (f, os.path.getsize(p)))


if __name__ == '__main__':
    main()
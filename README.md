# YD-Y95 逆向工程笔记（非官方）

这把键盘（银雕 YD-Y95 / “Y95 Keyboard”，`258A:0150`）的官方驱动 `OemDrv.exe` 难用、不更新、也没有官网。
这个仓库是把它**逆向出来、准备自己重写一个开源驱动**的工程资料：协议文档、结构化数据、通道工具和一个不依赖第三方库的协议实现。

> 目标：自己写一个干净、跨平台、开源、非商用的驱动软件。
> 本仓库只包含**我们自己逆向出的知识**，不包含官方安装包或反编译产物。

## 设备与协议一览

| 项目 | 值 |
|---|---|
| 2.4G 接收器 | `258A:0150`（本机实测） |
| 有线型号（官方 ini 登记） | `258A:010C` / `258A:019D` |
| 三模接收器（官方 ini 登记） | `3554:FA09` |
| 命令通道 | HID 集合 `0xFF02:0x0002`，报告 `0x13`，收发各 20 字节 |
| 帧格式 | `[13][命令][总包数][包序号][类型<<4 \| 长度][数据 ≤14][校验和]` |
| 灯效 | 128 字节配置块（`0x04` 写 / `0x44` 读）+ 512 字节调色板（`0x09`） |
| 改键 | 4 个按键层，每层 512 字节（`0x01` 写 / `0x41` 读） |
| 宏 | 命令 `0x03`，格式未完全还原（未实现） |
| 休眠 | 空闲几秒休眠，休眠后不响应命令，按任意键唤醒 |

详细说明见：

- [`docs/protocol.md`](docs/protocol.md) —— 通道、帧、命令表、读写语义、休眠/保活
- [`docs/lighting.md`](docs/lighting.md) —— 灯效号、配置块字段、速度/亮度/多彩、调色板、单色颜色组
- [`docs/keymap.md`](docs/keymap.md) —— 按键层的 4 字节记录、键位索引表、改键与恢复
- [`docs/vendor-analysis.md`](docs/vendor-analysis.md) —— 官方软件静态分析笔记（类、函数地址、设置模型）

## 目录

```
docs/                 协议与逆向笔记
data/                 从官方 ini/xml 解析出的结构化数据（JSON）+ 推导的默认按键层
protocol/             传输层无关的协议实现（单文件、零依赖）+ 自测
tools/                通道工具（PowerShell）、数据生成脚本、反汇编辅助脚本
vendor-derived/       从官方软件提取的设备图（仅本地参考，见其 README）
```

### data/

| 文件 | 内容 |
|---|---|
| `effects.json` | 20 个灯效：名称、写入配置块的灯效号 `hw`、参数对序号 `opt`、是否隐藏 |
| `key-layout.json` | 95 个键的图上矩形、VK 码、按键层索引、HID 用量（坐标基于 659×248 设备图） |
| `fn1-defaults.json` | FN1 层出厂功能（矩阵索引 → 4 字节记录） |
| `remap-functions.json` | 可改成的功能列表及 4 字节编码 |
| `default-layer.bin` | 由 VK→HID 推导的默认层 512 字节（**推导值**，实测请用工具读取） |

这些 JSON 由 `tools/gen_data.py` 从官方软件的 `KB.ini` / `text.xml` 生成，可重新生成。

## 快速开始

### 1) 读当前配置 / 按键层（不需要硬件知识，唤醒键盘即可）

```powershell
# 读灯效配置块（128 字节）
.\tools\yd-y95.ps1 -Mode read -Block cfg

# 读默认层 / FN1 层的按键表（512 字节），会保存到 data\captures\
.\tools\yd-y95.ps1 -Mode read -Block keys -Layer 0
.\tools\yd-y95.ps1 -Mode read -Block keys -Layer 1
```

键盘休眠时工具会提示“没有应答”，按一下键盘任意键再执行即可。

### 2) 改一个键（自动备份整层）

```powershell
# 把默认层第 9 号键（A）和第 78 号键（Delete）改成“播放/暂停”
.\tools\yd-y95.ps1 -Mode remap -Layer 0 -Keys "9,78" -Func "media:00cd" -Confirm
# 功能写法：key:<HID 用量> / media:<多媒体用量> / off
```

### 3) 在自己的程序里用协议实现

`protocol/yd-y95.js` 是单文件、零依赖的实现，只要给它两个方法（收发）即可：

```js
const YdY95 = require('./protocol/yd-y95.js');

const kb = new YdY95({
  send: (reportId, data) => device.sendReport(reportId, data),   // data 为不含报告 ID 的 19 字节
  onInput: (cb) => { /* 收到输入报告时调用 cb({ reportId, data })；返回取消订阅函数 */ },
});

const cfg = await kb.readConfig();            // 128 字节
console.log(YdY95.decodeConfig(cfg));         // { effectName: '随波逐流', speed: 4, ... }

const next = YdY95.withConfig(cfg, { effect: '呼吸模式', speed: 2, brightness: 1, rainbow: false });
await kb.writeConfig(next);                  // 写回并等待逐包回显

await kb.remap(0, [9], 'media:00cd');         // 改键
```

文件头里有 WebHID 和 node-hid 两种 transport 的接入示例。自测：

```bash
node protocol/test.js
```

## 状态

已经验证（在真键盘上逐字节读回确认过）：

- 灯效配置块读写、切换灯效、速度/亮度/多彩
- 默认层读写与改键（写入后回读校验、整层备份恢复）

只有静态分析、未在真机上验证：

- 单色颜色组（命令 `0x02`，126 R + 126 G + 126 B）
- 宏（命令 `0x03`）的完整格式
- 官方“高级功能”（如关窗口、锁屏等 `0x08xxxx` 编码）

未实现：

- 有线模式（官方软件走另一套 520 字节 Feature 报告协议，未逆向）
- 屏幕内容、DLL 注入类功能

## 合规说明

- 本仓库是为了**互操作性**而做的协议研究，不含官方软件的任何二进制、反编译代码或资源文件。
- `vendor-derived/keyboard.png` 是从官方软件目录提取的设备渲染图，只建议本地开发时参考；**公开仓库前请替换成自己绘制/拍摄的图**。
- 请勿把官方安装目录（`C:\Program Files (x86)\Y95 Keyboard\`）或其中任何文件提交到公开仓库。
- 作者声明非商用；开源前请自行选择一个 LICENSE（MIT / Apache-2.0 等）。
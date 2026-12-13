# 官方软件分析笔记

记录从 `OemDrv.exe`（Y95 Keyboard 官方驱动）逆向得到的结构，方便继续深挖（宏、屏幕、有线模式等）。
所有地址都是本机版本的（x86，镜像基址 `0x400000`）；换版本后地址会变，思路和数据结构仍然适用。

## 0. 调试日志

`Cfg.ini` 的 `[OPT]` 里：

```ini
Debug=1   ; 只输出到 OutputDebugString
Debug=2   ; 额外写文件：%USERPROFILE%\Desktop\Log.txt（路径写死在代码里）
```

日志会打印启动时的 HID 接口清单、设备匹配结果、Apply 标志、`Cfg(Load)/Cfg(Save)` 的完整字节、
`Read(3632)` 收到的帧等，是抓协议最省事的入口。
`ApplyNow=1` 可以让它每次改设置立即下发（默认 0，只在点保存时下发）。

## 1. 二进制概况

| 项 | 值 |
|---|---|
| 文件 | `OemDrv.exe`，2,627,584 字节，x86 MFC |
| 镜像基址 | `0x400000` |
| 配置 | `Cfg.ini`（UTF-16LE） |
| 设备数据 | `Dev/kb/<Wired,TriMode,Screen>/KB.ini`（型号、灯效表、按键表）、`keyimg.png` |
| 文本 | `Text/sc/text.xml`（灯效名、界面文案） |

## 2. 设备类与选择逻辑

设备列表项结构（步长 `0x22c`）：`+0 VID`、`+2 PID`、`+4 VID_Wireless`、`+6 PID_Wireless`、`+0xc Psd(6)`、
`+0x10` / `+0x14` 固件信息 `Fw`、`+0x18` 设备对象指针、`+0x42` 设备路径。

工厂按 `KB.ini` 的 `Fw` 值创建设备类：

| Fw | 类 | 构造 / vtable | 协议 |
|---|---|---|---|
| 22 | `CDev916KB` | ctor `0x486730`，vtable `0x60d3c8` | 916 Feature 协议（`03 B6`、`04 D4`…） |
| 24 / 26 | `CDevG5KB` | ctor `0x48a110`，vtable `0x60ebcc` | G5 520 字节 Feature 报告 |
| — | `CDev3632` | vtable `0x60c93c` | **2.4G 接收器的 20 字节命令通道（本仓库重点）** |
| — | `CDevComboFilm` | ctor `0x489d30` | 包装内层 G5 对象，桥接到外层的 3632 |

本机这把键盘的 `Fw=26`，无线 PID `0x0150`，实际通信由 `CDev3632`（接收器）完成：
`CDevG5KB::ApplySetting` 会构造一个临时 G5 对象，把它的 `+0x23c` 指向外层 `CDev3632`，
虚拟调用（SetLED 等）通过桥接最终落到 3632 的 `AccessData`。

## 3. 关键函数（CDev3632）

| 地址 | 函数 | 说明 |
|---|---|---|
| `0x485610` | `AccessData` | 分包写：14 字节/包，帧 `[13][cmd][总数][序号][类型<<4\|len][数据][和]` |
| `0x485ee0` | 校验和 | 20 字节求和 `& 0xFF` |
| `0x4860a0` | `SendData_3632` | WriteFile 20 字节，超时重试 3 次 |
| `0x485f30` | `GetData_3632` | ReadFile 20 字节（报告 ID 预置 0x13） |
| `0x4861d0` | `SendCMD_3632` | 带应答的命令（`r[1]&0x7F==cmd`、`r[1]&0x80` 表示重发） |
| `0x4858b0` | 读数据块 | 命令置 0x40，发 1 包，收多包 |
| `0x485300` | 收一帧 | 从服务线程队列取 20 字节 |
| `0x4850e0` | `ServiceThread_3632` | 接收线程；日志里的 `Read(3632)` 就是它打的 |
| `0x40bac0` | `Watcher_Thread_3632` | 等接收器上线（`OnNewDongle`） |
| `0x4865e0` | `CDev3632::ApplySetting` | 入口：判断在线、Sleep、构造 G5 临时对象、调用 `G5::ApplySetting` |
| `0x486530` | 读配置块 | 调 `0x48c950` 之前先 `GetLED` |
| `0x486490` | `SetRealData` | 实时数据（命令 `0x88`） |
| `0x4864e0` | 单字节命令 | 命令 `0x8E`/`0x0E` |
| `0x485e50` | `SetScreenParam` | 屏幕数据帧（命令 `0x0B`） |

设置侧（`CDevG5KB`）：

| 地址 | 函数 | 说明 |
|---|---|---|
| `0x48c950` | 配置块更新 | 把设置写进 128 字节配置块：灯效号、每灯效亮度/速度/多彩 |
| `0x48c410` | `FillMatrix` | 构造按键层数据（144 键 × 16 字节 × 4 层） |
| `0x48c8a0` | 层压缩 | 把内存矩阵转成 512 字节的按键层 |
| `0x48cd00` | `G5::ApplySetting` | 按标志位依次发 按键层/宏/配置块/调色板/颜色组 |
| `0x48b0b0` | 读 G5 块 | `0x86` + GET 读回 |
| `0x411e40` | LedOpt 解析 | 解析 `KB.ini` 的 `LedOptN` 表 |
| `0x40e070` | 主配置读取 | 读 `Cfg.ini` / `KB.ini` 的各个键 |

## 4. 设备对象里的设置模型

（`C` = `dev->[0x10]->[0x20] + 0x18`，即配置结构）

| 偏移 | 内容 |
|---|---|
| `dev+0x243c` | 当前灯效（界面选择，对应灯效表序号） |
| `dev+0x2440` | 当前颜色组编号 |
| `dev+0x2444` | 颜色组脏标记（`1<<组号`），apply 时决定是否发颜色组 |
| `dev+0x2448` | 每键颜色数组：`dev+0x2448 + (144*组 + 键)*4`，每组 144 个 COLORREF |
| `dev+0x270` | 灯珠数量（本机 126） |
| `dev+0x2f88 + 36*e` | 灯效 e 的运行时设置：`[0]速度档 [1]亮度档 [2]多彩 [3]方向/速度值` + 8 个颜色 |
| `C+0x2e50` | `SpeedHW`（速度档 → 硬件值） |
| `C+0x2e70` | `LightHW`（亮度档 → 硬件值） |
| `C+0x2fd4` | `GaoshouGroupNum` |
| `C+0x2fd6` | `StartGp`（配置块颜色组基址，本机 0x20） |
| `C+0x2fd9` | 灯效数量 |
| `C+0x2f04` | `GaoshouIndex`（高手模式灯效号，本机 18） |
| `C+0x2fe0..2` | `RGBIndex`（调色板三通道偏移） |
| `C+0x2fe3..5` | `GameRGBIndex`（颜色组三平面偏移） |
| `C+0x2fe6` | `RandomVal`（多彩时的低 4 位值，本机 7） |
| `C+0x3018 + 40*(n-1)` | `LedOpt` 表：`[0]=1 [1]=首列 [2]=第二列 [3]=speed [4]=light [5]=direct [6]=random [7]=color [8..39]=8 个颜色` |

## 5. KB.ini 关键项

```ini
[OPT]
Fw=26                 ; 选设备类
VID=0x258a
PID=0x019D            ; 有线 PID
VID_Wireless=0x258a
PID_Wireless=0x0150   ; 无线接收器 PID
Light=0,1,2,3,4       ; 亮度档
LightHW=1,5,10,15,20  ; 亮度档 → 硬件值
Speed=0,1,2,3,4
SpeedHW=0,1,2,3,4
RGBIndex=0,1,2
GameRGBIndex=0,1,2
RandomVal=...         ; 多彩值（运行时读，实测 7）
GaoshouIndex=18
KbLayout=0
FillKeyWhenHasFunc=1

; //hw effect speed light direct random color
LedOpt1=1,1,0,1,0,1,1
...
```

`[KEY]` 段每个键一行：

```ini
;Esc
K1=20,21,50,52, 0x02,0x1B,0x00,0
```

含义：`x1,y1,x2,y2`（设备图上的键帽矩形）、类型（2 = 按键，9 = 旋钮）、VK 码、未知、**矩阵索引**。
`[FN1]` 段则是 `K1=0x09,0x01,0x08FF0000` —— 前两个字节未知，**32 位值就是 4 字节记录**（大端）。

## 6. 复现方法

1. 装官方软件，`Cfg.ini` 设 `Debug=2`、`ApplyNow=1`，操作一遍界面，读桌面 `Log.txt`。
2. 用本仓库的 `tools/yd-y95.ps1 -Mode monitor` 被动监听命令通道（不发送数据），对照日志里的
   `Cfg(Load)/Cfg(Save)` 字节理解每个块。
3. 想验证写入：先用 `-Mode read` 备份，再用 `-Mode write` / `-Mode remap` 发同样的字节，
   读回确认后再恢复备份。

## 7. 已知但未完成的部分

- 宏（命令 `0x03`）：官方 `FillMatrix` 之外还有一段宏数据打包逻辑（`0x48cd00` 里 `Macro[%d]` 日志附近），
  块长度为 512 的倍数、按块号写；每键宏的触发和延时字段还没解。
- 官方“高级功能”编码（`0x08xxxxxx`）：`KB.ini [FN1]` 里能看到一部分（关窗口、锁屏等），
  没有逐一测试。
- 屏幕：`0x0B` 只确定了时钟/内存布局，其他页面未分析。
- 有线模式：`CDev916KB` / `CDevG5KB` 的 520 字节 Feature 协议只做了文档记录，未在真机上验证。
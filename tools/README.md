# 工具说明

| 文件 | 说明 |
|---|---|
| `yd-y95.ps1` | 命令通道工具：读/写数据块、改键、被动监听。Windows PowerShell 5.1 即可，不需要装 Python |
| `gen_data.py` | 从官方软件目录的 `KB.ini` / `text.xml` 生成 `data/*.json` 和 `data/default-layer.bin` |
| `gen_protocol.py` | 把 `data/*.json` 嵌进 `protocol/yd-y95.js`（改了数据后重新生成） |
| `dis.py` | 区间反汇编，自动标注 IAT 调用名和静态字符串（需要 capstone + pefile） |
| `xrefs.py` | 查某个地址的引用（call/jmp/立即数）（需要 capstone + pefile） |

## 反汇编辅助脚本

```bash
python -m venv .venv
.venv\Scripts\pip install -r tools/requirements.txt

# 反汇编 CDev3632::SetMatrix
.venv\Scripts\python tools\dis.py "C:\Program Files (x86)\Y95 Keyboard\OemDrv.exe" 0x485af0 +0x40

# 找对某个字符串/函数的引用
.venv\Scripts\python tools\xrefs.py "C:\Program Files (x86)\Y95 Keyboard\OemDrv.exe" 0x5f9218
```

## 通道工具（PowerShell）

```powershell
# 读
.\tools\yd-y95.ps1 -Mode read -Block cfg
.\tools\yd-y95.ps1 -Mode read -Block keys -Layer 1
.\tools\yd-y95.ps1 -Mode read -Block rgb
.\tools\yd-y95.ps1 -Mode read -Block group -Layer 0

# 写（先备份！）
.\tools\yd-y95.ps1 -Mode write -Block cfg -File .\backup\cfg.bin -Confirm

# 改键（自动备份整层到 .\backup\）
.\tools\yd-y95.ps1 -Mode remap -Layer 0 -Keys "9,78" -Func "media:00cd" -Confirm

# 被动监听（不发送数据，可看唤醒/休眠帧和键盘回包）
.\tools\yd-y95.ps1 -Mode monitor -Seconds 60
```

注意：

- 键盘空闲几秒会休眠，命令没应答时按一下任意键再执行
- 官方软件开着时最好先退出，避免两边同时下发
- `-Mode remap` 的 `-Keys` 是**矩阵索引**（见 `data/key-layout.json`），不是键盘上第几个键
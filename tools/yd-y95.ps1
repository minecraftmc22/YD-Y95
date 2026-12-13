# YD-Y95 / Y95 Keyboard 命令通道工具（只依赖 Windows 自带的 PowerShell + hid.dll）
#
# 这把键盘经 2.4G 接收器通信时，厂商命令走集合 0xFF02:0x0002、报告 0x13、20 字节定长帧：
#   [13][命令][总包数][包序号][类型<<4 | 本包长度][数据 ≤14 字节][校验和 = 前 19 字节之和 & 0xFF]
# 读数据块：命令置 0x40，发 1 包请求，键盘按同样格式分包回传
# 写数据块：逐包发送，键盘把每一包原样回显作为确认
#
# 用法：
#   # 读（不需要 -Confirm）
#   .\yd-y95.ps1 -Mode read -Block cfg                    # 灯效配置块 128 字节
#   .\yd-y95.ps1 -Mode read -Block keys -Layer 0 -Out .\data\captures\layer0.bin
#   .\yd-y95.ps1 -Mode read -Block rgb                    # 灯效调色板 512 字节
#   .\yd-y95.ps1 -Mode read -Block group -Layer 0         # 单色颜色组 126*3 字节
#
#   # 写（必须 -Confirm）
#   .\yd-y95.ps1 -Mode write -Block cfg -File .\cfg.bin -Confirm
#   .\yd-y95.ps1 -Mode write -Block keys -Layer 1 -File .\layer1.bin -Confirm
#
#   # 改键：把第 0 层的 A(9) 和 Delete(78) 改成多媒体“播放/暂停”
#   .\yd-y95.ps1 -Mode remap -Layer 0 -Keys "9,78" -Func "media:00cd" -Confirm
#   # 功能写法：key:<HID 用量十六进制> / media:<多媒体用量> / off
#
#   # 监听：打印键盘主动上报的帧（含唤醒/休眠通知），不发送任何数据
#   .\yd-y95.ps1 -Mode monitor -Seconds 30
#
# 说明：
#   · 键盘空闲几秒就休眠，休眠后不响应任何命令；按任意键唤醒后马上执行
#   · 写入前建议先 -Mode read 备份整块；remap 会自动把整层备份到 .\backup\
#   · 官方软件开着时最好先退出，避免两边同时下发
param(
    [ValidateSet('read', 'write', 'remap', 'monitor', 'list')]
    [string]$Mode = 'read',
    [ValidateSet('cfg', 'rgb', 'group', 'keys')]
    [string]$Block = 'cfg',
    [int]$Layer = 0,
    [string]$Keys = '',
    [string]$Func = '',
    [string]$File = '',
    [string]$Out = '',
    [int]$Seconds = 30,
    [string]$Vid = '258A',
    [string]$ProdId = '0150',
    [switch]$Confirm
)

$ErrorActionPreference = 'Stop'

$src = @"
using System;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using Microsoft.Win32.SafeHandles;

public sealed class YdChannel : IDisposable {
  [StructLayout(LayoutKind.Sequential)] public struct GUID { public uint a; public ushort b, c; [MarshalAs(UnmanagedType.ByValArray, SizeConst = 8)] public byte[] d; }
  [StructLayout(LayoutKind.Sequential)] public struct IFACE { public int cbSize; public GUID ClassGuid; public int Flags; public IntPtr Reserved; }
  [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] public struct DETAIL { public int cbSize; [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 1024)] public string DevicePath; }
  [StructLayout(LayoutKind.Sequential)] public struct CAPS {
    public ushort Usage, UsagePage, InputReportByteLength, OutputReportByteLength, FeatureReportByteLength;
    [MarshalAs(UnmanagedType.ByValArray, SizeConst = 17)] public ushort[] Reserved;
    public ushort NumberLinkCollectionNodes, NumberInputButtonCaps, NumberInputValueCaps, NumberInputDataIndices,
                   NumberOutputButtonCaps, NumberOutputValueCaps, NumberOutputDataIndices,
                   NumberFeatureButtonCaps, NumberFeatureValueCaps, NumberFeatureDataIndices; }
  [StructLayout(LayoutKind.Sequential)] public struct OV { public IntPtr Internal, InternalHigh; public uint Offset, OffsetHigh; public IntPtr hEvent; }

  [DllImport("hid.dll")] public static extern void HidD_GetHidGuid(out GUID g);
  [DllImport("hid.dll")] public static extern bool HidD_GetPreparsedData(SafeFileHandle h, out IntPtr p);
  [DllImport("hid.dll")] public static extern bool HidD_FreePreparsedData(IntPtr p);
  [DllImport("hid.dll")] public static extern int HidP_GetCaps(IntPtr p, ref CAPS c);
  [DllImport("setupapi.dll", SetLastError = true, CharSet = CharSet.Unicode)] public static extern IntPtr SetupDiGetClassDevs(ref GUID g, IntPtr enumerator, IntPtr parent, int flags);
  [DllImport("setupapi.dll", SetLastError = true)] public static extern bool SetupDiEnumDeviceInterfaces(IntPtr set, IntPtr dev, ref GUID g, int index, ref IFACE d);
  [DllImport("setupapi.dll", SetLastError = true, CharSet = CharSet.Unicode)] public static extern bool SetupDiGetDeviceInterfaceDetailW(IntPtr set, ref IFACE d, ref DETAIL detail, int size, out int required, IntPtr dev);
  [DllImport("setupapi.dll")] public static extern bool SetupDiDestroyDeviceInfoList(IntPtr set);
  [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)] public static extern SafeFileHandle CreateFileW(string name, uint access, uint share, IntPtr sa, int disp, uint flags, IntPtr tmpl);
  [DllImport("kernel32.dll", SetLastError = true)] public static extern bool ReadFile(SafeFileHandle h, IntPtr buf, int len, out int read, IntPtr ov);
  [DllImport("kernel32.dll", SetLastError = true)] public static extern bool WriteFile(SafeFileHandle h, byte[] buf, int len, out int written, IntPtr ov);
  [DllImport("kernel32.dll", SetLastError = true)] public static extern bool GetOverlappedResult(SafeFileHandle h, IntPtr ov, out int n, bool wait);
  [DllImport("kernel32.dll", SetLastError = true)] public static extern bool CancelIo(SafeFileHandle h);
  [DllImport("kernel32.dll", SetLastError = true)] public static extern uint WaitForSingleObject(IntPtr h, uint ms);
  [DllImport("kernel32.dll", SetLastError = true)] public static extern IntPtr CreateEventW(IntPtr sa, bool manual, bool state, string name);
  [DllImport("kernel32.dll", SetLastError = true)] public static extern bool CloseHandle(IntPtr h);

  public const byte ReportId = 0x13;
  public const int FrameLen = 20;
  public const int Chunk = 14;
  public const byte ReadFlag = 0x40;

  SafeFileHandle h;
  IntPtr buf = Marshal.AllocHGlobal(FrameLen), ov = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(OV))), ev;

  public static string Find(string vid, string pid) {
    GUID g; HidD_GetHidGuid(out g);
    IntPtr set = SetupDiGetClassDevs(ref g, IntPtr.Zero, IntPtr.Zero, 0x12);
    string found = null;
    for (int i = 0; found == null; i++) {
      IFACE d = new IFACE(); d.cbSize = Marshal.SizeOf(typeof(IFACE));
      if (!SetupDiEnumDeviceInterfaces(set, IntPtr.Zero, ref g, i, ref d)) break;
      DETAIL det = new DETAIL(); det.cbSize = 8; int req;
      if (!SetupDiGetDeviceInterfaceDetailW(set, ref d, ref det, Marshal.SizeOf(typeof(DETAIL)), out req, IntPtr.Zero)) continue;
      if (det.DevicePath.IndexOf("vid_" + vid + "&pid_" + pid, StringComparison.OrdinalIgnoreCase) < 0) continue;
      SafeFileHandle hh = CreateFileW(det.DevicePath, 0, 3, IntPtr.Zero, 3, 0, IntPtr.Zero);
      if (hh.IsInvalid) continue;
      IntPtr pp; CAPS c = new CAPS();
      if (HidD_GetPreparsedData(hh, out pp)) { HidP_GetCaps(pp, ref c); HidD_FreePreparsedData(pp); }
      hh.Close();
      if (c.UsagePage == 0xFF02 && c.Usage == 2 && c.InputReportByteLength == FrameLen) found = det.DevicePath;
    }
    SetupDiDestroyDeviceInfoList(set);
    return found;
  }

  public void Open(string path) {
    h = CreateFileW(path, unchecked((uint)0xC0000000), 3, IntPtr.Zero, 3, 0x40000000, IntPtr.Zero);
    if (h.IsInvalid) throw new Exception("打开设备失败，Win32 错误 " + Marshal.GetLastWin32Error());
    ev = CreateEventW(IntPtr.Zero, false, false, null);
  }
  public void Dispose() {
    if (h != null) h.Close();
    if (ev != IntPtr.Zero) CloseHandle(ev);
    Marshal.FreeHGlobal(buf); Marshal.FreeHGlobal(ov);
  }

  public byte[] ReadFrame(int timeoutMs) {
    for (int i = 0; i < FrameLen; i++) Marshal.WriteByte(buf, i, 0);
    Marshal.WriteByte(buf, 0, ReportId);
    OV o = new OV(); o.hEvent = ev;
    Marshal.StructureToPtr(o, ov, false);
    int n = 0;
    bool done = ReadFile(h, buf, FrameLen, out n, ov);
    int err = Marshal.GetLastWin32Error();
    if (!done && err != 997) throw new Exception("读取失败，Win32 错误 " + err);
    if (!done) {
      if (WaitForSingleObject(ev, (uint)timeoutMs) != 0) {
        CancelIo(h); GetOverlappedResult(h, ov, out n, true);
        return null;
      }
      GetOverlappedResult(h, ov, out n, false);
    }
    byte[] f = new byte[FrameLen];
    Marshal.Copy(buf, f, 0, FrameLen);
    return f;
  }

  public void WriteFrame(byte[] f) {
    IntPtr wov = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(OV))), wev = CreateEventW(IntPtr.Zero, false, false, null);
    try {
      OV o = new OV(); o.hEvent = wev;
      Marshal.StructureToPtr(o, wov, false);
      int n = 0;
      bool done = WriteFile(h, f, FrameLen, out n, wov);
      if (!done) {
        if (Marshal.GetLastWin32Error() != 997) throw new Exception("写入失败，Win32 错误 " + Marshal.GetLastWin32Error());
        if (WaitForSingleObject(wev, 2000) != 0) { CancelIo(h); GetOverlappedResult(h, wov, out n, true); throw new Exception("写入超时"); }
        GetOverlappedResult(h, wov, out n, false);
      }
      if (n != FrameLen) throw new Exception("写入不完整：" + n);
    } finally { CloseHandle(wev); Marshal.FreeHGlobal(wov); }
  }

  public static int Sum(byte[] f) { int s = 0; for (int i = 0; i < FrameLen - 1; i++) s += f[i]; return s & 0xff; }
  public static string Hex(byte[] b) {
    StringBuilder sb = new StringBuilder();
    for (int i = 0; i < b.Length; i++) { sb.Append(b[i].ToString("x2")); if (i != b.Length - 1) sb.Append(' '); }
    return sb.ToString();
  }
  public static byte[] Build(byte cmd, byte total, byte index, byte type, byte[] chunk) {
    byte[] f = new byte[FrameLen];
    f[0] = ReportId; f[1] = cmd; f[2] = total; f[3] = index;
    f[4] = (byte)(((type & 0x0f) << 4) | chunk.Length);
    Array.Copy(chunk, 0, f, 5, chunk.Length);
    f[FrameLen - 1] = (byte)Sum(f);
    return f;
  }

  /// 读一个数据块；键盘不应答返回 null。cmd 是写入命令号（cfg=4, keys=1, group=2, rgb=9）
  public byte[] ReadBlock(byte cmd, byte type) {
    for (int attempt = 0; attempt < 2; attempt++) {
      while (ReadFrame(0) != null) { }               // 清掉旧回包
      byte[][] parts = null; int total = -1, got = 0;
      Stopwatch sw = Stopwatch.StartNew();
      long nextRequest = 0;
      while (sw.ElapsedMilliseconds < 2600) {
        if (sw.ElapsedMilliseconds >= nextRequest) {
          WriteFrame(Build((byte)(ReadFlag | cmd), 1, 0, type, new byte[0]));
          nextRequest = sw.ElapsedMilliseconds + 350;
        }
        byte[] f = ReadFrame(120);
        if (f == null) continue;
        if ((f[1] & 0x7f) != (ReadFlag | cmd) || (f[1] & 0x80) != 0) continue;
        if (total < 0) { total = f[2] & 0x7f; parts = new byte[total][]; }
        int idx = f[3], len = f[4] & 0x0f;
        if (idx >= total || parts[idx] != null) continue;
        parts[idx] = new byte[len];
        Array.Copy(f, 5, parts[idx], 0, len);
        nextRequest = sw.ElapsedMilliseconds + 350;
        if (++got == total) {
          int size = 0; foreach (byte[] p in parts) size += p.Length;
          byte[] data = new byte[size]; int o = 0;
          foreach (byte[] p in parts) { Array.Copy(p, 0, data, o, p.Length); o += p.Length; }
          return data;
        }
      }
    }
    return null;
  }

  /// 写一个数据块，逐包等回显；返回未确认的包号，-1 表示全部确认
  public int WriteBlock(byte cmd, byte type, byte[] data) {
    int total = (data.Length + Chunk - 1) / Chunk;
    for (int i = 0; i < total; i++) {
      int len = Math.Min(Chunk, data.Length - i * Chunk);
      byte[] chunk = new byte[len];
      Array.Copy(data, i * Chunk, chunk, 0, len);
      byte[] f = Build(cmd, (byte)total, (byte)i, type, chunk);
      bool ok = false;
      for (int t = 0; t < 3 && !ok; t++) {
        Thread.Sleep(15);
        WriteFrame(f);
        Stopwatch sw = Stopwatch.StartNew();
        while (!ok && sw.ElapsedMilliseconds < 800) {
          byte[] r = ReadFrame((int)Math.Max(1, 800 - sw.ElapsedMilliseconds));
          if (r == null) break;
          if ((r[1] & 0x7f) == cmd && r[3] == i) ok = true;
        }
      }
      if (!ok) return i;
    }
    return -1;
  }
}
"@

Add-Type -TypeDefinition $src -ErrorAction Stop

# 块定义：写入命令号、读取类型、期望长度
$blocks = @{
    cfg   = @{ cmd = 0x04; size = 128; typeMode = 'none' }
    rgb   = @{ cmd = 0x09; size = 512; typeMode = 'none' }
    group = @{ cmd = 0x02; size = 378; typeMode = 'group' }
    keys  = @{ cmd = 0x01; size = 512; typeMode = 'layer' }
}

function HexDump([byte[]]$b) {
    for ($i = 0; $i -lt $b.Length; $i += 16) {
        $row = $b[$i..([Math]::Min($i + 15, $b.Length - 1))]
        $hex = ($row | ForEach-Object { '{0:x2}' -f $_ }) -join ' '
        $asc = -join ($row | ForEach-Object { if ($_ -ge 32 -and $_ -lt 127) { [char]$_ } else { '.' } })
        '{0:x4}: {1}  {2}' -f $i, $hex.PadRight(47), $asc
    }
}

$path = [YdChannel]::Find($Vid, $ProdId)
if (-not $path) {
    Write-Output "没有找到命令通道（集合 0xFF02:0x0002，收发 20 字节）。确认键盘已通过 2.4G 接收器连接。"
    exit 1
}

if ($Mode -eq 'list') {
    Write-Output "命令通道: $path"
    exit 0
}

$ch = New-Object YdChannel
$ch.Open($path)
try {
    $def = $blocks[$Block]
    $type = 0
    if ($def.typeMode -eq 'layer') { $type = [Math]::Max(0, [Math]::Min(15, $Layer)) }
    elseif ($def.typeMode -eq 'group') { $type = [Math]::Max(0, [Math]::Min(15, $Layer)) }

    if ($Mode -eq 'read') {
        $data = $ch.ReadBlock([byte]$def.cmd, [byte]$type)
        if ($null -eq $data) {
            Write-Output "没有应答。键盘可能处于休眠，请按任意键唤醒后立刻重试。"
            exit 2
        }
        Write-Output ("块 {0}{1}: {2} 字节" -f $Block, $(if ($def.typeMode -eq 'none') { '' } else { " (类型 $type)" }), $data.Length)
        Write-Output (HexDump $data)
        $target = if ($Out) { $Out } else { Join-Path $PSScriptRoot ("..\data\captures\{0}{1}.bin" -f $Block, $(if ($def.typeMode -eq 'none') { '' } else { "-$type" })) }
        $dir = Split-Path $target -Parent
        if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir | Out-Null }
        [IO.File]::WriteAllBytes($target, $data)
        Write-Output ("已保存到 " + $target)
    }
    elseif ($Mode -eq 'write' -or $Mode -eq 'remap') {
        if (-not $Confirm) { Write-Output '写入需要 -Confirm'; exit 1 }

        if ($Mode -eq 'write') {
            if (-not $File) { Write-Output '写入需要 -File（整块二进制文件）'; exit 1 }
            $data = [IO.File]::ReadAllBytes($File)
            if ($data.Length -ne $def.size) { Write-Output ("块 {0} 需要 {1} 字节，文件是 {2} 字节" -f $Block, $def.size, $data.Length); exit 1 }
            $bad = $ch.WriteBlock([byte]$def.cmd, [byte]$type, $data)
            if ($bad -ge 0) { Write-Output ("第 {0} 包没有回显，写入未完成。可重试或先检查键盘是否在线。" -f $bad); exit 3 }
            $check = $ch.ReadBlock([byte]$def.cmd, [byte]$type)
            if ($null -eq $check) { Write-Output '写入完成但回读没有应答。'; exit 2 }
            Write-Output ("写入并回读成功：{0} 字节，{1}" -f $check.Length, $(if ($check.Length -eq $data.Length -and (Compare-Object $check $data -SyncWindow 0).Count -eq 0) { '内容一致' } else { '内容不一致！' }))
        }
        else {
            # remap：-Layer 层，-Keys "索引,索引"，-Func "key:05 / media:00cd / off"
            $layer = $ch.ReadBlock(0x01, [byte]$Layer)
            if ($null -eq $layer) { Write-Output '读取按键层没有应答，请按任意键唤醒后重试。'; exit 2 }
            $idxs = @($Keys -split '[, ]+' | Where-Object { $_ -ne '' } | ForEach-Object { [int]$_ })
            if ($idxs.Count -eq 0) { Write-Output '-Keys 需要按键索引，例如 "9,78"'; exit 1 }
            $record = New-Object byte[] 4
            $parts = $Func -split ':'
            switch ($parts[0]) {
                'off' { }
                'key' { $record[3] = [Convert]::ToByte($parts[1], 16) }
                'media' {
                    $u = [Convert]::ToInt32($parts[1], 16)
                    $record[0] = 0x02; $record[1] = 0x00
                    $record[2] = [byte](($u -shr 8) -band 0xff); $record[3] = [byte]($u -band 0xff)
                }
                default { Write-Output '-Func 写法：key:05 / media:00cd / off'; exit 1 }
            }
            $backupDir = Join-Path $PSScriptRoot '..\backup'
            if (-not (Test-Path $backupDir)) { New-Item -ItemType Directory -Path $backupDir | Out-Null }
            $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
            [IO.File]::WriteAllBytes((Join-Path $backupDir ("layer{0}-{1}.bin" -f $Layer, $stamp)), $layer)
            $next = [byte[]]$layer.Clone()
            foreach ($i in $idxs) {
                if ($i -lt 0 -or (($i + 1) * 4) -gt $next.Length) { Write-Output ("索引 {0} 超出范围" -f $i); exit 1 }
                [Array]::Copy($record, 0, $next, $i * 4, 4)
            }
            $bad = $ch.WriteBlock(0x01, [byte]$Layer, $next)
            if ($bad -ge 0) { Write-Output ("第 {0} 包没有回显，写入未完成（备份在 backup\\）" -f $bad); exit 3 }
            $back = $ch.ReadBlock(0x01, [byte]$Layer)
            $ok = $true
            foreach ($i in $idxs) {
                for ($k = 0; $k -lt 4; $k++) { if ($back[$i * 4 + $k] -ne $record[$k]) { $ok = $false } }
            }
            Write-Output ("改键{0}：层 {1} 的 {2} → {3}" -f $(if ($ok) { '成功' } else { '回读不一致' }), $Layer, ($idxs -join ', '), $Func)
            Write-Output ("备份: " + (Join-Path $backupDir ("layer{0}-{1}.bin" -f $Layer, $stamp)))
            if (-not $ok) { exit 4 }
        }
    }
    elseif ($Mode -eq 'monitor') {
        $sw = [Diagnostics.Stopwatch]::StartNew()
        Write-Output "监听中（$Seconds 秒），Ctrl+C 结束…"
        while ($sw.Elapsed.TotalSeconds -lt $Seconds) {
            $f = $ch.ReadFrame(500)
            if ($null -eq $f) { continue }
            Write-Output ('{0}  {1}' -f $sw.Elapsed.TotalMilliseconds.ToString('000000.0'), [YdChannel]::Hex($f))
        }
    }
}
finally {
    $ch.Dispose()
}
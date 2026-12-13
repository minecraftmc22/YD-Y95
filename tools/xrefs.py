# 查找对某个地址的引用（直接 call/jmp、push 立即数、mov 立即数、绝对内存操作数）
#
# 依赖：pip install capstone pefile
# 用法：python tools/xrefs.py <OemDrv.exe> <目标地址> [最多输出条数]
#   python tools/xrefs.py "...\OemDrv.exe" 0x5f9218      # 找字符串 "Start Apply" 的引用
#   python tools/xrefs.py "...\OemDrv.exe" 0x4860a0      # 找对 SendData 的调用
import re
import struct
import sys

import pefile
from capstone import Cs, CS_ARCH_X86, CS_MODE_32

path, target_s = sys.argv[1], sys.argv[2]
limit = int(sys.argv[3]) if len(sys.argv) > 3 else 40
target = int(target_s, 16)

pe = pefile.PE(path, fast_load=True)
base = pe.OPTIONAL_HEADER.ImageBase
text = next(s for s in pe.sections if s.Name.rstrip(b'\0') == b'.text')
code = text.get_data()
text_va = base + text.VirtualAddress
md = Cs(CS_ARCH_X86, CS_MODE_32)

hits = []
# 1) 直接 call/jmp rel32
for m in re.finditer(rb'\xe8', code):
    i = m.start()
    if i + 5 <= len(code) and text_va + i + 5 + struct.unpack_from('<i', code, i + 1)[0] == target:
        hits.append((i, 'call'))
for m in re.finditer(rb'\xe9', code):
    i = m.start()
    if i + 5 <= len(code) and text_va + i + 5 + struct.unpack_from('<i', code, i + 1)[0] == target:
        hits.append((i, 'jmp'))
# 2) 立即数（push/mov 等）
pat = struct.pack('<I', target)
for m in re.finditer(re.escape(pat), code):
    hits.append((m.start(), 'imm'))

# 打印命中处前后几条指令
seen = set()
out = 0
for off, kind in sorted(hits):
    if off in seen:
        continue
    seen.add(off)
    start = max(0, off - 24)
    ins = list(md.disasm(code[start:off + 8], text_va + start))
    print(f'--- {kind} @ 0x{text_va + off:x}')
    for k in ins[-4:]:
        print(f'  0x{k.address:x}  {k.mnemonic} {k.op_str}')
    out += 1
    if out >= limit:
        break
print(f'共 {len(seen)} 处（显示 {out} 处）')
# 区间反汇编（带 IAT 调用名和静态字符串注释）
#
# 依赖：pip install capstone pefile
# 用法：python tools/dis.py <OemDrv.exe> <起始地址> <结束地址|+长度>
#   python tools/dis.py "C:\Program Files (x86)\Y95 Keyboard\OemDrv.exe" 0x485610 0x4858b0
#   python tools/dis.py ... 0x4865e0 +0x150
import re
import struct
import sys

import pefile
from capstone import Cs, CS_ARCH_X86, CS_MODE_32


def load_code(path):
    pe = pefile.PE(path, fast_load=True)
    pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY['IMAGE_DIRECTORY_ENTRY_IMPORT']])
    base = pe.OPTIONAL_HEADER.ImageBase
    text = next(s for s in pe.sections if s.Name.rstrip(b'\0') == b'.text')
    code = text.get_data()
    text_va = base + text.VirtualAddress
    iat = {}
    for entry in getattr(pe, 'DIRECTORY_ENTRY_IMPORT', []):
        for imp in entry.imports:
            if imp.name:
                iat[imp.address] = imp.name.decode(errors='replace')
    thunk = {}
    for m in re.finditer(rb'\xff\x25', code):
        i = m.start()
        if i + 6 <= len(code):
            slot = struct.unpack_from('<I', code, i + 2)[0]
            if slot in iat:
                thunk[text_va + i] = iat[slot]
    return pe, base, text, code, text_va, iat, thunk


def annotate_imm(pe, base, v):
    """把立即数当字符串/数据看一眼"""
    try:
        data = pe.get_data(v - base, 64)
    except Exception:
        return ''
    u = data.decode('utf-16le', errors='ignore').split('\0')[0][:40]
    if len(u) > 2 and u.isprintable():
        return f'   ; L"{u}"'
    a = data.split(b'\0')[0][:40].decode('latin1')
    if len(a) > 2 and all(32 <= ord(c) < 127 for c in a):
        return f'   ; "{a}"'
    return ''


def main():
    path, start_s, end_s = sys.argv[1], sys.argv[2], sys.argv[3]
    pe, base, text, code, text_va, iat, thunk = load_code(path)
    start = int(start_s, 16)
    end = start + int(end_s[1:], 16) if end_s.startswith('+') else int(end_s, 16)
    off = start - text_va
    md = Cs(CS_ARCH_X86, CS_MODE_32)
    for ins in md.disasm(code[off:off + (end - start)], start):
        note = ''
        m = re.search(r'\[0x([0-9a-f]+)\]$', ins.op_str)
        if m and int(m.group(1), 16) in iat:
            note = '   ; ' + iat[int(m.group(1), 16)]
        if ins.mnemonic in ('call', 'jmp') and ins.op_str.startswith('0x'):
            t = int(ins.op_str, 16)
            if t in thunk:
                note = '   ; ' + thunk[t]
        if ins.mnemonic in ('push', 'mov') and re.search(r'0x[0-9a-f]{6}$', ins.op_str):
            v = int(re.search(r'0x([0-9a-f]{6})$', ins.op_str).group(1), 16)
            if base < v < base + pe.OPTIONAL_HEADER.SizeOfImage:
                note += annotate_imm(pe, base, v)
        print(f'0x{ins.address:06x}  {ins.bytes.hex():<22} {ins.mnemonic} {ins.op_str}{note}')


if __name__ == '__main__':
    main()
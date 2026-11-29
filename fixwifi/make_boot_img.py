import struct
PAGE = 4096
def al(n):
    return (n + PAGE - 1) // PAGE * PAGE
header = bytearray(open('boot_template/header.bin', 'rb').read())
ramdisk = open('boot_template/ramdisk.img', 'rb').read()
img = open('AnyKernel3/Image', 'rb').read()
dtb = open('AnyKernel3/dtb', 'rb').read()
struct.pack_into('<I', header, 8, len(img))
struct.pack_into('<I', header, 16, len(ramdisk))
struct.pack_into('<I', header, 1648, len(dtb))
out = bytes(header)
out += img + b'\0' * (al(len(img)) - len(img))
out += ramdisk + b'\0' * (al(len(ramdisk)) - len(ramdisk))
out += dtb + b'\0' * (al(len(dtb)) - len(dtb))
# 校验 DTB 段顺序：第一个 DTB 必须是机型 dtb（Gauguin / qcom,qrd）。
# 顺序反了 bootloader 会把平台基础树交给内核，机型节点会缺失。
magic = b'\xd0\x0d\xfe\xed'
p = dtb.find(magic)
total = struct.unpack_from('>I', dtb, p + 4)[0] if p >= 0 else 0
first = dtb[p:p + total] if p >= 0 else b''
if p != 0 or b'qcom,qrd' not in first:
    raise SystemExit('::error::DTB 顺序错误：第一个 DTB 不是机型 dtb（缺 qcom,qrd）')
print('[img] dtb 段首个 DTB = 机型 dtb, 大小', total)
open('out/kernel.img', 'wb').write(out)
print('[img] boot.img built:', len(out), 'bytes')

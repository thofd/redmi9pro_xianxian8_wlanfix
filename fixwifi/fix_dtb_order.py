#!/usr/bin/env python3
"""
重排 AnyKernel3/dtb 里的多 DTB 顺序。

背景（重要，别删）：
    高通 boot.img 的 v2 header 有一个 dtb_size 字段，指向 ramdisk 之后的一段
    数据，这段数据里可以塞多个 FDT（设备树）。bootloader 启动时从这段里
    挑出与本机匹配的 DTB 传给内核。

    原厂 boot.img（gauguin / Redmi Note 9 Pro）的排列是：
        [0] 机型 DTB  model = "Qualcomm Technologies, Inc. Gauguin"
                          compatible = qcom,lagoon-qrd / qcom,lagoon / qcom,qrd
        [1] 平台 DTB  model = "Qualcomm Technologies, Inc. Lagoon SoC"
                          compatible = qcom,lagoon

    而 build.sh 里是：
        cat $(find out/arch/arm64/boot/dts/vendor/qcom/ -type f -name "*.dtb") > AnyKernel3/dtb
    find 的遍历顺序不保证，编译出来的顺序经常是反的（平台 DTB 在前）。
    bootloader 若按"取第一个匹配/第一个"的策略工作，内核就会拿到平台基础树，
    缺少机型专属节点（触摸、摄像头、马达、指纹…），表现为开机后功能异常。

    所以这里按 compatible 把机型 DTB 排到前面，与原厂顺序保持一致。
    只做排序，不改内容、不增删字节，dtb_size 与分段边界都不受影响。

用法：python3 fix_dtb_order.py <dtb 文件路径>
"""
import struct
import sys

FDT_MAGIC = b'\xd0\x0d\xfe\xed'
# 机型级 compatible（更具体的那个），命中即排前面
DEVICE_HINTS = (b'qcom,qrd', b'gauguin')


def split_segments(blob):
    """按 FDT 魔数把 dtb 段切成一个个完整 DTB。"""
    segs = []
    i = 0
    while True:
        j = blob.find(FDT_MAGIC, i)
        if j < 0:
            break
        total = struct.unpack_from('>I', blob, j + 4)[0]
        if total <= 0 or j + total > len(blob):
            break
        segs.append(blob[j:j + total])
        i = j + total
    return segs


def is_device_dtb(seg):
    """机型 DTB 的 compatible 里带更具体的 qcom,qrd / gauguin。"""
    for hint in DEVICE_HINTS:
        if hint in seg:
            return True
    return False


def main():
    if len(sys.argv) < 2:
        print("用法: fix_dtb_order.py <dtb 文件>", file=sys.stderr)
        return 1
    path = sys.argv[1]
    blob = open(path, 'rb').read()
    segs = split_segments(blob)
    if len(segs) <= 1:
        print("[dtb-order] %s: 只有 %d 个 DTB，无需重排" % (path, len(segs)))
        return 0

    ordered = sorted(segs, key=lambda s: 0 if is_device_dtb(s) else 1)
    before = ['device' if is_device_dtb(s) else 'platform' for s in segs]
    after = ['device' if is_device_dtb(s) else 'platform' for s in ordered]
    if before == after:
        print("[dtb-order] %s: 顺序已正确 %s" % (path, after))
        return 0

    out = b''.join(ordered)
    if len(out) != len(blob):
        print("[dtb-order] 错误: 重排后长度变了 %d -> %d" % (len(blob), len(out)),
              file=sys.stderr)
        return 1
    open(path, 'wb').write(out)
    print("[dtb-order] %s: 已重排 %s -> %s" % (path, before, after))
    return 0


if __name__ == '__main__':
    sys.exit(main())

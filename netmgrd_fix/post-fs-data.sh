#!/system/bin/sh
# netmgrd 指针 tag 崩溃修复 —— 开机早期把补丁版二进制挂载到 /vendor/bin/netmgrd
#
# 为什么要 tmpfs 中转：/data 以 nosuid 挂载，直接从 /data bind 到 /vendor 会让 init
# 在执行时命中 SELinux 的 nosuid_transition 拒绝（execute_no_trans 同样被拒），
# netmgrd 会一直起不来。所以在 /data 下建一个不带 nosuid 的 tmpfs 当中转站。
#
# 安全闸（两级）：
#   1) 整体指纹：/vendor/bin/netmgrd 的 SHA-256 等于制作补丁时的基线 → 直接挂载
#   2) 偏移兜底：整体指纹不同（OTA 改了别处）但 0x114090 处仍是未打补丁的
#      `bl ds_free`（小端 9c8e0394）→ 按兼容模式挂载并记录警告
#   两条都不满足就跳过，绝不用旧二进制覆盖来路不明的系统文件。
#   确需强制（已自行确认无风险）：touch /data/adb/netmgrd_tagfix.force
#
# 任何一步失败都直接退出，不改动系统 —— 原版二进制照常使用，不影响开机。

MODDIR=${0%/*}
SRC="$MODDIR/netmgrd"
STAGE=/data/local/nmp
DST=/vendor/bin/netmgrd
LOG=/data/local/tmp/netmgrd_tagfix.log
FORCE=/data/adb/netmgrd_tagfix.force

# 制作补丁时的原版 netmgrd 基线：MIUI 12.5 / gauguin / 4.19.272-xiaoxian
BASELINE_SHA256="fe4de6e60219f47dc45d26f7d6d6e48d4f3b0fd9539c52a89954cb5a9cc8c42f"
# 补丁版自身的指纹，用于挂载后回读校验
PATCHED_SHA256="109d8323b22a8353011e5c6813cb3573f14cae24e83c204666611d4c2bd90fba"
# netmgr_sm_modem_disconnected_in_inited 内那条 cbz 守护的 bl ds_free
PATCH_OFF=0x114090
BL_ORIG="9c8e0394"

log() { echo "[$(date '+%m-%d %H:%M:%S')] $*" >> "$LOG"; }
sha() { sha256sum "$1" 2>/dev/null | awk '{print $1}'; }
insn4() { dd if="$1" bs=1 skip=$((PATCH_OFF)) count=4 2>/dev/null | od -An -tx1 | tr -d ' \n'; }

log "=== post-fs-data 开始 ==="

if [ ! -f "$SRC" ]; then
    log "补丁文件不存在，跳过"
    exit 0
fi

# ---- 安全闸 ----
if [ -e "$FORCE" ]; then
    log "检测到强制开关 $FORCE，跳过校验"
else
    cur=$(sha "$DST")
    if [ -z "$cur" ]; then
        log "读取 $DST 失败，跳过"
        exit 0
    fi

    if [ "$cur" = "$BASELINE_SHA256" ]; then
        log "基线校验通过"
    elif [ "$(insn4 "$DST")" = "$BL_ORIG" ]; then
        log "整体指纹与基线不同（$cur），但 0x114090 处仍是原版 bl ds_free"
        log "按兼容模式继续；如出现异常请重新用 patch_netmgrd.py 生成补丁"
    else
        log "系统 netmgrd 已变更且补丁偏移不匹配，本次不挂载"
        log "  baseline: $BASELINE_SHA256"
        log "  current : $cur"
        log "  0x114090: $(insn4 "$DST")（期望 $BL_ORIG）"
        # 留一份原版，方便在电脑上重新生成补丁后直接对比
        if cp -f "$DST" /data/local/tmp/netmgrd.stock 2>/dev/null; then
            log "  已备份原版到 /data/local/tmp/netmgrd.stock"
        fi
        log "  请用 patch_netmgrd.py 对新版重新生成补丁；"
        log "  确认无风险可 touch $FORCE 强制挂载"
        exit 0
    fi
fi

# 已有挂载先清掉，避免叠加（开机早期 netmgrd 尚未启动，这里不会 busy）
umount "$DST" 2>/dev/null

mkdir -p "$STAGE"
mount -t tmpfs -o size=16m,mode=755 tmpfs "$STAGE" 2>/dev/null
if ! mountpoint -q "$STAGE" 2>/dev/null; then
    # 老 busybox 无 mountpoint，用 /proc/mounts 兜底
    grep -q " $STAGE tmpfs " /proc/mounts || { log "tmpfs 挂载失败，跳过"; exit 0; }
fi

cp -f "$SRC" "$STAGE/netmgrd" || { log "复制失败，跳过"; exit 0; }
chmod 755 "$STAGE/netmgrd"
chown root:shell "$STAGE/netmgrd" 2>/dev/null
chcon u:object_r:vendor_netmgrd_exec:s0 "$STAGE/netmgrd" 2>/dev/null

A=$(sha "$SRC")
B=$(sha "$STAGE/netmgrd")
if [ "$A" != "$B" ]; then
    log "中转文件校验失败（$A != $B），跳过"
    exit 0
fi
if [ -n "$PATCHED_SHA256" ] && [ "$A" != "$PATCHED_SHA256" ]; then
    log "警告：模块内二进制指纹异常（$A），预期 $PATCHED_SHA256"
fi

mount -o bind "$STAGE/netmgrd" "$DST" || { log "bind 挂载失败，跳过"; exit 0; }

C=$(sha "$DST")
if [ "$C" = "$A" ]; then
    log "补丁挂载成功 sha256=$C"
else
    log "挂载后校验不符（$C），回滚"
    umount "$DST" 2>/dev/null
fi

log "=== post-fs-data 结束 ==="
exit 0

#!/system/bin/sh
# 安装钩子：Magisk 的 install_module 与 KernelSU 的 ksud 都会在把文件就位前执行本脚本。
# 这里只做一件事 —— 告诉用户本机的 netmgrd 是否与制作补丁时的基线一致。
#
# 注意：已装过本模块时 /vendor/bin/netmgrd 是 bind mount 出来的补丁版，
# 这里不去 umount（避免安装过程中 netmgrd 服务被 init 拉起时短暂用回原版），
# 而是把「原版基线」和「本模块补丁版」两个指纹都视为正常。

BASELINE="fe4de6e60219f47dc45d26f7d6d6e48d4f3b0fd9539c52a89954cb5a9cc8c42f"
PATCHED="109d8323b22a8353011e5c6813cb3573f14cae24e83c204666611d4c2bd90fba"

ui_print "*******************************"
ui_print " netmgrd 指针 Tag 崩溃修复 v1.1"
ui_print "*******************************"
ui_print " "

cur=$(sha256sum /vendor/bin/netmgrd 2>/dev/null | awk '{print $1}')

if [ "$cur" = "$BASELINE" ]; then
    ui_print "- 原版 netmgrd 指纹校验通过"
elif [ "$cur" = "$PATCHED" ]; then
    ui_print "- 检测到本模块已在生效（挂载中是补丁版）"
elif [ -z "$cur" ]; then
    ui_print "- 读不到 /vendor/bin/netmgrd，跳过指纹校验"
else
    ui_print "- 警告：本机 netmgrd 与基线不一致"
    ui_print "  baseline: $BASELINE"
    ui_print "  current : $cur"
    ui_print "  模块会正常安装，但开机时默认不挂载，"
    ui_print "  以免用旧二进制覆盖新版。确认无风险后执行："
    ui_print "  touch /data/adb/netmgrd_tagfix.force"
fi

ui_print " "
ui_print "- 重启后生效，日志见 /data/local/tmp/netmgrd_tagfix.log"

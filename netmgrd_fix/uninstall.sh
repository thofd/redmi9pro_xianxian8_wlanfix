#!/system/bin/sh
# 卸载模块时解除挂载，恢复原版 netmgrd（原文件始终未被修改）

umount /vendor/bin/netmgrd 2>/dev/null
umount /data/local/nmp 2>/dev/null

rm -f /data/adb/netmgrd_tagfix.force
rm -f /data/local/tmp/netmgrd_tagfix.log
rm -rf /data/local/nmp

# 重载服务，立即恢复原版
killall netmgrd 2>/dev/null
exit 0

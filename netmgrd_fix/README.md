# netmgrd Tag 指针崩溃修复模块

修补 `netmgr_sm_modem_disconnected_in_inited()` 中对**已被截断的 tag 指针**调用 `ds_free()` 所触发的 scudo SIGABRT，消除 modem 断连引发的系统重启。

## 病灶

```
netmgr_sm_modem_disconnected_in_inited @ 0x113f48（628 字节）

114088  60 16 40 f9   ldr  x0, [x19, #0x28]    ; x0 = evt->tag
11408c  40 00 00 b4   cbz  x0, 0x114094        ; 空则跳过
114090  1f 20 03 d5   nop                      ; ← 原 bl ds_free@plt（0x94038e9c）
114094  e8 02 40 39   ldrb w8, [x23]
```

`evt->tag` 是借来的、生命周期已经结束的指针，且被截断过。free 它 → scudo 检测到堆块头不合法 → `SIGABRT`。  

修复只把这一条 `bl` 改成 `nop`，全二进制其余 8 处 `ds_free` 调用点原样保留，其余字节完全不变。

## 文件

| 文件 | 说明 |
|---|---|
| `netmgrd` | 补丁版二进制，SHA-256 `109d8323b22a8353…` |
| `post-fs-data.sh` | 开机早期 tmpfs 中转 + bind mount，带原版指纹校验 |
| `customize.sh` | 安装时校验本机 `netmgrd` 是否与基线一致 |
| `uninstall.sh` | 卸载时解除挂载并重启服务 |
| `META-INF/` | Magisk / TWRP 兼容安装入口 |
| `baseline.sha256` | 制作补丁时的原版指纹与补丁版指纹 |

## 安装

三种方式任选：

1. **随内核 AK3 卡刷包自动安装**（推荐）  
   `kernel-*.zip` 里已经内嵌本模块，刷内核时若检测到 `/data/adb/ksud` 会自动装/更新。
2. **KernelSU / SukiSU 管理器** → 模块 → 从本地安装 → 选 `netmgrd_tagfix-v1.1.zip`
3. **Magisk** → 模块 → 从本地安装

装完重启，验证：

```bash
su -c 'cat /data/local/tmp/netmgrd_tagfix.log'
su -c 'sha256sum /vendor/bin/netmgrd'   # 应为 109d8323b22a8353…
```

## 系统更新后

`post-fs-data.sh` 会先做两级判断再决定挂不挂：

| 判断 | 结果 |
|---|---|
| `/vendor/bin/netmgrd` 的 SHA-256 == 基线 `fe4de6e60219f47d…` | 正常挂载 |
| 整体指纹变了，但 `0x114090` 处仍是原版 `bl ds_free`（`9c8e0394`） | 按兼容模式挂载，日志写警告 |
| 两者都不满足（偏移也变了） | **不挂载**，原版照常运行；原文件备份到 `/data/local/tmp/netmgrd.stock` |

第三种情况下重新生成补丁：

```bash
adb pull /data/local/tmp/netmgrd.stock netmgrd.stock
python patch_netmgrd.py -i netmgrd.stock -o netmgrd.patched
# 用新文件替换 netmgrd_fix/netmgrd，并同步 post-fs-data.sh 里的
# BASELINE_SHA256（原版）与 PATCHED_SHA256（新补丁），以及 baseline.sha256
```

如果确认新版只是版本号变了、偏移未变，可以临时强制：

```bash
su -c 'touch /data/adb/netmgrd_tagfix.force'
```

## 已知限制

- 只修 `netmgr_sm_modem_disconnected_in_inited` 这一处，不是通用加固。
- 补丁后该路径不再 free，每次 modem 断连泄漏一个极小堆块（该指针本来也不归这条路径所有）。
- `/vendor/etc/init/netmgrd.rc` 里该服务**没有** `critical` 标记，所以重启并非由 init 的 critical 服务机制触发；去掉崩溃源即可。

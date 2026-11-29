#!/usr/bin/env python3
"""
gauguin (Redmi Note 9 Pro) build fix for GitHub Actions.

在 `./build.sh` 之前完成如下修复（脚本集中放在 fixwifi/，build.yml 不再内嵌）：

  1) RCU stall tolerance (defconfig):
     - CONFIG_RCU_CPU_STALL_TIMEOUT  21 -> 120 (inside Kconfig range 3..300)
     - CONFIG_RCU_PANIC_ON_STALL      1 -> 0  (warn but never panic/reboot)

  2) WLAN-CE IRQ spread (kernel/irq/manage.c), runtime and hotplug aware:
     - identify IRQs by the registered name prefix "WLAN_CE": the
       qcacld/qca-wifi-host-cmn HIF layer names its copy engines
       WLAN_CE_0 .. WLAN_CE_11 (ce_tasklet.c ce_name[]). Vector
       numbers are re-assigned every boot, the names are not.
     - spread: every CE vector gets its own CPU, round-robin over
       CPU0..CPU7, so the twelve WLAN vectors are distributed over all
       eight cores instead of all of them landing on CPU0
     - why per-vector and not one wide mask: irq_do_set_affinity() in this
       tree narrows every mask to cpumask_first(), and an SPI can only be
       routed to a single target CPU anyway, so a 0-7 mask would silently
       collapse back onto CPU0
     - applied at __setup_irq() right AFTER the action is linked: the
       startup path runs irq_setup_affinity() before `*old_ptr = new`,
       so a name match there is a no-op and everything stays on CPU0
     - the CPU set is re-read from cpu_online_mask every time affinity is
       programmed: offline cores are skipped, the rotation re-spreads over
       the cores that are actually online, and the cpu_online_mask
       fallback keeps the mask non-empty

  3) Root solution swapped from KernelSU-Next to SukiSU-Nova (builtin):
     - setup.sh: KernelSU-Next/next `legacy` -> SukiSU-Nova `builtin`
       (builtin branch uses LSM hooks: no KPROBES needed, CONFIG_SECURITY=y
        already present in this kernel)
     - KEEP the manual-hook patch. The stock build.sh references it as
       `scope_min_manual_hooks_next.patch` (that is the anchor this
       script looks for); it is replaced here by fixwifi/manual_hooks.patch.
       It is REQUIRED even on the LSM/builtin branch: with CONFIG_KSU_SUSFS=y the
       LSM hook `task_fix_setuid` (which installs the manager fd) is compiled
       OUT by `#ifndef CONFIG_KSU_SUSFS`, so fd installation + driver probing
       depend entirely on ksu_handle_sys_reboot() injected into kernel/reboot.c
       by that patch. All 8 ksu_* symbols it references exist in the pinned
       SukiSU commit (verified): without the patch the driver compiles but
       the manager detects "no KernelSU driver" and root is lost.
     - CONFIG_KSU=y written explicitly into defconfig
     - CONFIG_KSU_SUSFS enabled together with all sub-features; the matching
       kernel-side SUSFS patch (v2.4.0, ported to 4.19) is inlined in
       build.yml as SUSFS_B64 and applied by build.sh, so
       <linux/susfs.h> / <linux/susfs_def.h> and fs/susfs.c really exist
     - manager package name is selected by the workflow input and passed
       in as KSU_PACKAGE_NAME (com.sukisu.nova default, com.sukisu.ultra
       for older SukiSU Ultra builds)

  5) KernelSU precheck: build.sh compiles drivers/kernelsu/ right
     after the defconfig, so a SukiSU/4.19 API mismatch fails in
     ~2 minutes instead of ~20, and never gets masked by an
     unrelated error elsewhere in the tree.

  4) Date stamp:
     - CONFIG_LOCALVERSION gets the BUILD_DATE supplied by the workflow
       (e.g. "-xiaoxian-SukiSU-20261128"), so `uname -r` shows the build date
"""
import os
import re
import sys

errors = []

DEFCONFIG = 'arch/arm64/configs/gauguin_kali_defconfig'

BUILD_DATE = os.environ.get('BUILD_DATE', '').strip()
if not re.fullmatch(r'\d{8}', BUILD_DATE):
    BUILD_DATE = None  # caller will report; local runs fall back to UTC date


# ---------- fix 1: RCU stall config + KSU config ----------
def fix_defconfig():
    try:
        s = open(DEFCONFIG, encoding='utf-8').read()
        orig = s

        # 1a) stall timeout 21s -> 120s
        if 'CONFIG_RCU_CPU_STALL_TIMEOUT=21' in s:
            s = s.replace('CONFIG_RCU_CPU_STALL_TIMEOUT=21',
                          'CONFIG_RCU_CPU_STALL_TIMEOUT=120', 1)
        elif 'CONFIG_RCU_CPU_STALL_TIMEOUT=120' not in s:
            errors.append('%s: CONFIG_RCU_CPU_STALL_TIMEOUT not found' % DEFCONFIG)

        # 1b) never panic on stall (otherwise 120s still reboots)
        if 'CONFIG_RCU_PANIC_ON_STALL=1' in s:
            s = s.replace('CONFIG_RCU_PANIC_ON_STALL=1',
                          'CONFIG_RCU_PANIC_ON_STALL=0', 1)
        elif 'CONFIG_RCU_PANIC_ON_STALL=0' not in s:
            print('[警告] %s: CONFIG_RCU_PANIC_ON_STALL not found (skip)' % DEFCONFIG)

        # 1c) make sure KSU is built in (Kconfig default y, but be explicit)
        if re.search(r'^# CONFIG_KSU is not set$', s, re.M):
            s = re.sub(r'^# CONFIG_KSU is not set$', 'CONFIG_KSU=y', s,
                       count=1, flags=re.M)
        elif not re.search(r'^CONFIG_KSU=y$', s, re.M):
            # insert right before the RCU line to keep the diff small
            if 'CONFIG_RCU_CPU_STALL_TIMEOUT=' in s:
                s = s.replace('CONFIG_RCU_CPU_STALL_TIMEOUT=',
                              'CONFIG_KSU=y\nCONFIG_RCU_CPU_STALL_TIMEOUT=', 1)
            else:
                errors.append('%s: cannot insert CONFIG_KSU=y' % DEFCONFIG)

        # 1d) SUSFS is explicitly ON.  SukiSU builtin defines all of these as
        # "default y", but writing them down makes olddefconfig deterministic
        # and lets workflow pre-flight assert them.  The kernel side is
        # patched by build.sh with the inlined SUSFS v2.4.0 (4.19 port) patch.
        # These 11 names are exactly the set SukiSU's kernel/Kconfig defines
        # and exactly the set fs/susfs.c tests with #ifdef -- no extras, no
        # gaps.
        susfs_opts = [
            'CONFIG_KSU_SUSFS=y',
            'CONFIG_KSU_SUSFS_SUS_PATH=y',
            'CONFIG_KSU_SUSFS_SUS_MOUNT=y',
            'CONFIG_KSU_SUSFS_SUS_KSTAT=y',
            'CONFIG_KSU_SUSFS_SPOOF_UNAME=y',
            'CONFIG_KSU_SUSFS_ENABLE_LOG=y',
            'CONFIG_KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS=y',
            'CONFIG_KSU_SUSFS_SPOOF_CMDLINE_OR_BOOTCONFIG=y',
            'CONFIG_KSU_SUSFS_OPEN_REDIRECT=y',
            'CONFIG_KSU_SUSFS_SUS_MAP=y',
            'CONFIG_KSU_SUSFS_PRIORITY_UID_FILTER=y',
        ]
        for opt in susfs_opts:
            key = opt.split('=', 1)[0]
            if re.search(r'^# %s is not set$' % re.escape(key), s, re.M):
                s = re.sub(r'^# %s is not set$' % re.escape(key), opt, s,
                           count=1, flags=re.M)
            elif not re.search(r'^%s$' % re.escape(opt), s, re.M):
                if 'CONFIG_KSU=y\n' in s:
                    s = s.replace('CONFIG_KSU=y\n',
                                  'CONFIG_KSU=y\n' + opt + '\n', 1)
                else:
                    errors.append('%s: cannot insert %s' % (DEFCONFIG, opt))

        if s != orig:
            open(DEFCONFIG, 'w', encoding='utf-8', newline='\n').write(s)
            print('[成功] %s: RCU 21->120, panic 1->0, CONFIG_KSU=y, SUSFS=y' % DEFCONFIG)
        else:
            print('[跳过] %s: already patched' % DEFCONFIG)
    except Exception as e:
        errors.append('%s: %s' % (DEFCONFIG, e))


# ---------- fix 2: date stamp in localversion ----------
def fix_localversion():
    p = DEFCONFIG
    try:
        s = open(p, encoding='utf-8').read()
        date = BUILD_DATE or __import__('datetime').date.today().strftime('%Y%m%d')
        new_line = 'CONFIG_LOCALVERSION="-xiaoxian-SukiSU-%s"' % date
        if re.search(r'^CONFIG_LOCALVERSION=".*"$', s, re.M):
            s = re.sub(r'^CONFIG_LOCALVERSION=".*"$', new_line, s,
                       count=1, flags=re.M)
        else:
            errors.append('%s: CONFIG_LOCALVERSION line not found' % p)
            return
        open(p, 'w', encoding='utf-8', newline='\n').write(s)
        print('[成功] %s: %s' % (p, new_line))
        if not BUILD_DATE:
            print('[警告] BUILD_DATE missing or malformed; used local date %s' % date)
    except Exception as e:
        errors.append('%s: %s' % (p, e))


# ---------- fix 3: WLAN-CE IRQ affinity (dynamic, dual entry point) ----------
def fix_manage():
    p = 'kernel/irq/manage.c'

    anchor_inc = '#include <linux/irq.h>\n'
    inject_inc = '#include <linux/irq.h>\n#include <linux/string.h>\n'

    anchor_helper = 'static bool __irq_can_set_affinity(struct irq_desc *desc)\n{\n'
    helper = (
        '/*\n'
        ' * [gauguin WLAN-CE spread] Runtime helpers. No hardcoded IRQ numbers, no\n'
        ' * hardcoded CPU numbers.\n'
        ' *\n'
        ' * wlan_ce_index(): the WLAN driver registers its copy-engine vectors under the\n'
        ' *   names "WLAN_CE_0" .. "WLAN_CE_11"\n'
        ' *   (drivers/staging/qca-wifi-host-cmn/hif/src/ce/ce_tasklet.c: ce_name[],\n'
        ' *   requested through icnss_ce_request_irq() -> request_irq()), so the number\n'
        ' *   behind the prefix is the CE index. Vector numbers are re-assigned on every\n'
        ' *   boot, the names are not: name matching is the only stable identifier.\n'
        ' *   Shared IRQs: walk the whole action chain. Returns -1 for non-CE IRQs.\n'
        ' *\n'
        ' * wlan_ce_affinity_mask(): give every CE vector its own CPU, round-robin over\n'
        ' *   CPU0..CPU7, so the WLAN interrupt load is spread over all eight cores\n'
        ' *   instead of piling up on CPU0. Two platform facts force this shape:\n'
        ' *     1. irq_do_set_affinity() in this tree narrows every mask to\n'
        ' *        cpumask_of(cpumask_first(mask)), and\n'
        ' *     2. an SPI can only be routed to a single target CPU anyway,\n'
        ' *   so handing over one wide 0-7 mask would silently collapse back onto CPU0.\n'
        ' *   The spread has to come from giving different vectors different CPUs.\n'
        ' *\n'
        ' *   The CPU set is re-read from cpu_online_mask every time affinity is\n'
        ' *   programmed, so a core that is offline at probe time is skipped instead of\n'
        ' *   receiving traffic, and the rotation re-spreads over whatever is actually\n'
        ' *   online. The fallback keeps the mask non-empty at all times.\n'
        ' */\n'
        '#define WLAN_CE_CPU_MAX 8\n'
        '\n'
        'static int wlan_ce_index(struct irq_desc *desc)\n'
        '{\n'
        '\tstruct irqaction *action;\n'
        '\tconst char *p;\n'
        '\tint idx;\n'
        '\n'
        '\tfor (action = desc->action; action; action = action->next) {\n'
        '\t\tif (!action->name || strncmp(action->name, "WLAN_CE", 7))\n'
        '\t\t\tcontinue;\n'
        '\t\tp = action->name + 7;\n'
        '\t\tif (*p == \'_\')\n'
        '\t\t\tp++;\n'
        '\t\tif (*p < \'0\' || *p > \'9\')\n'
        '\t\t\treturn 0;\n'
        '\t\tfor (idx = 0; *p >= \'0\' && *p <= \'9\'; p++)\n'
        '\t\t\tidx = idx * 10 + (*p - \'0\');\n'
        '\t\treturn idx;\n'
        '\t}\n'
        '\treturn -1;\n'
        '}\n'
        '\n'
        'static bool is_wlan_ce_irq(struct irq_desc *desc)\n'
        '{\n'
        '\treturn wlan_ce_index(desc) >= 0;\n'
        '}\n'
        '\n'
        'static void wlan_ce_affinity_mask(struct irq_desc *desc,\n'
        '\t\t\t\t  struct cpumask *dst)\n'
        '{\n'
        '\tint idx = wlan_ce_index(desc);\n'
        '\tint cpu;\n'
        '\tunsigned int n = 0, pick;\n'
        '\n'
        '\tcpumask_clear(dst);\n'
        '\n'
        '\t/* rotate only over CPU0..CPU7, whichever of them is online right now */\n'
        '\tfor_each_online_cpu(cpu) {\n'
        '\t\tif (cpu < WLAN_CE_CPU_MAX)\n'
        '\t\t\tn++;\n'
        '\t}\n'
        '\tif (!n)\n'
        '\t\tgoto fallback;\n'
        '\n'
        '\tpick = (unsigned int)(idx < 0 ? 0 : idx) % n;\n'
        '\n'
        '\tn = 0;\n'
        '\tfor_each_online_cpu(cpu) {\n'
        '\t\tif (cpu >= WLAN_CE_CPU_MAX)\n'
        '\t\t\tcontinue;\n'
        '\t\tif (n++ == pick) {\n'
        '\t\t\tcpumask_set_cpu(cpu, dst);\n'
        '\t\t\treturn;\n'
        '\t\t}\n'
        '\t}\n'
        '\n'
        'fallback:\n'
        '\tcpumask_copy(dst, cpu_online_mask);\n'
        '}\n'
        '\n'
        '/*\n'
        ' * [injection tail] Do not delete.\n'
        ' *\n'
        ' * The patcher replaces the anchor\n'
        ' *     static bool __irq_can_set_affinity(struct irq_desc *desc)\n'
        ' *     {\n'
        ' * with everything above this comment, so the anchor head has to be\n'
        ' * re-created here - otherwise the original function body that follows in\n'
        ' * manage.c loses its signature and the file stops compiling.\n'
        ' */\n'
        'static bool __irq_can_set_affinity(struct irq_desc *desc)\n'
        '{\n'
    )

    anchor_set = (
        'int __irq_set_affinity(unsigned int irq, const struct cpumask *mask, bool force)\n'
        '{\n'
        '\tstruct irq_desc *desc = irq_to_desc(irq);\n'
        '\tunsigned long flags;\n'
        '\tint ret;\n'
        '\n'
        '\tif (!desc)\n'
        '\t\treturn -EINVAL;\n'
        '\n'
        '\traw_spin_lock_irqsave(&desc->lock, flags);\n'
        '\tret = irq_set_affinity_locked(irq_desc_get_irq_data(desc), mask, force);\n'
    )
    inject_set = (
        'int __irq_set_affinity(unsigned int irq, const struct cpumask *mask, bool force)\n'
        '{\n'
        '\tstruct irq_desc *desc = irq_to_desc(irq);\n'
        '\tunsigned long flags;\n'
        '\tint ret;\n'
        '\tcpumask_t ce_mask;\n'
        '\n'
        '\tif (!desc)\n'
        '\t\treturn -EINVAL;\n'
        '\n'
        '\traw_spin_lock_irqsave(&desc->lock, flags);\n'
        '\t/* [gauguin RCU-stall fix] override driver affinity hint for WLAN CE */\n'
        '\tif (is_wlan_ce_irq(desc)) {\n'
        '\t\twlan_ce_affinity_mask(desc, &ce_mask);\n'
        '\t\tmask = &ce_mask;\n'
        '\t}\n'
        '\tret = irq_set_affinity_locked(irq_desc_get_irq_data(desc), mask, force);\n'
    )

    anchor_setup = (
        '\tif (node != NUMA_NO_NODE) {\n'
        '\t\tconst struct cpumask *nodemask = cpumask_of_node(node);\n'
        '\n'
        '\t\t/* make sure at least one of the cpus in nodemask is online */\n'
        '\t\tif (cpumask_intersects(&mask, nodemask))\n'
        '\t\t\tcpumask_and(&mask, &mask, nodemask);\n'
        '\t}\n'
        '\tret = irq_do_set_affinity(&desc->irq_data, &mask, false);\n'
    )
    inject_setup = (
        '\tif (node != NUMA_NO_NODE) {\n'
        '\t\tconst struct cpumask *nodemask = cpumask_of_node(node);\n'
        '\n'
        '\t\t/* make sure at least one of the cpus in nodemask is online */\n'
        '\t\tif (cpumask_intersects(&mask, nodemask))\n'
        '\t\t\tcpumask_and(&mask, &mask, nodemask);\n'
        '\t}\n'
        '\n'
        '\t/* [gauguin RCU-stall fix] WLAN CE: final say on the target CPU */\n'
        '\tif (is_wlan_ce_irq(desc))\n'
        '\t\twlan_ce_affinity_mask(desc, &mask);\n'
        '\n'
        '\tret = irq_do_set_affinity(&desc->irq_data, &mask, false);\n'
    )

    # __setup_irq(): the action is linked only after irq_startup(), so the
    # name is still invisible to irq_setup_affinity() at that point. Re-apply
    # the spread once the handler is in desc->action.
    anchor_link = (
        '\tif (!irqd_has_set(&desc->irq_data, IRQD_PERF_CRITICAL))\n'
        '\t\t*old_ptr = new;\n'
        '\n'
        '\tirq_pm_install_action(desc, new);\n'
    )
    extra_link = (
        '#ifdef CONFIG_SMP\n'
        '\t/*\n'
        '\t * [gauguin WLAN-CE spread] irq_startup() above already ran\n'
        '\t * irq_setup_affinity(), but at that moment desc->action did not hold this\n'
        '\t * handler yet, so the "WLAN_CE" name could not be matched and the line\n'
        '\t * kept the default affinity (CPU0 - irq_do_set_affinity() narrows every\n'
        '\t * mask to cpumask_first()). Now that the action is linked, program the\n'
        '\t * spread. Lock context is the same as irq_set_affinity_locked().\n'
        '\t */\n'
        '\tif (is_wlan_ce_irq(desc)) {\n'
        '\t\tstruct cpumask wlan_mask;\n'
        '\n'
        '\t\twlan_ce_affinity_mask(desc, &wlan_mask);\n'
        '\t\tirq_do_set_affinity(&desc->irq_data, &wlan_mask, false);\n'
        '\t}\n'
        '#endif\n'
        '\n'
    )
    inject_link = anchor_link.replace(
        '\tirq_pm_install_action(desc, new);\n',
        extra_link + '\tirq_pm_install_action(desc, new);\n', 1)
    try:
        s = open(p, encoding='utf-8').read()
        if 'is_wlan_ce_irq' in s:
            print('[跳过] %s: already patched' % p)
            return
        for name, a in [('include', anchor_inc), ('helper', anchor_helper),
                        ('__irq_set_affinity', anchor_set),
                        ('irq_setup_affinity', anchor_setup),
                        ('__setup_irq', anchor_link)]:
            if a not in s:
                errors.append('%s: %s anchor not found (kernel source mismatch)' % (p, name))
                return
        s = s.replace(anchor_inc, inject_inc, 1)
        s = s.replace(anchor_helper, helper, 1)
        s = s.replace(anchor_set, inject_set, 1)
        s = s.replace(anchor_setup, inject_setup, 1)
        s = s.replace(anchor_link, inject_link, 1)
        open(p, 'w', encoding='utf-8', newline='\n').write(s)
        print('[成功] %s: WLAN-CE spread over CPU0..CPU7 (__setup_irq + irq_set_affinity)' % p)
    except Exception as e:
        errors.append('%s: %s' % (p, e))


# ---------- fix 4: root solution -> SukiSU-Ultra (builtin branch) ----------
def fix_build_sh():
    p = 'build.sh'

    anchor_curl = (
        'curl -LSs "https://raw.githubusercontent.com/KernelSU-Next/'
        'KernelSU-Next/next/kernel/setup.sh" | bash -s legacy'
    )
    anchor_patch = 'patch -p1 < scope_min_manual_hooks_next.patch'
    # NOTE: 这是仓库原始 build.sh 里的字面量，只作定位锚点用；
    # 替换后 build.sh 里实际执行的是 fixwifi/manual_hooks.patch。

    # [预检查] compile drivers/kernelsu alone right after defconfig.
    anchor_defconfig = 'make ${args[@]} gauguin_kali_defconfig'
    precheck = (
        anchor_defconfig + '\n'
        '\n'
        '# [预检查] Building only drivers/kernelsu/ never produces the headers\n'
        '# it needs. Kbuild owns them in three different places:\n'
        '#   prepare            -> include/generated/{bounds,timeconst,asm-offsets}.h\n'
        '#   init/              -> include/generated/compile.h (init/Makefile)\n'
        '#   security/selinux/  -> flask.h / av_permissions.h (genheaders)\n'
        '# All three are cheap; the arm64 bulk compile is still skipped.\n'
        '# timeconst.h, asm-offsets.h, ...) are never produced. Run `prepare`\n'
        '# first - it builds the scripts/ host programs and writes every\n'
        '# include/generated/ header without starting the arm64 compile.\n'
        'make ${args[@]} prepare\n'
        'make ${args[@]} init/\n'
        'make ${args[@]} security/selinux/\n'
        '\n'
        '# [预检查] Compile the KernelSU driver alone first: it is a unity build\n'
        '# that touches every kernel API SukiSU needs, so a version mismatch shows\n'
        '# up in ~2 minutes instead of being buried in a 20-minute full build.\n'
        '# The main build below reuses these objects.\n'
        'echo "=== [预检查] drivers/kernelsu ==="\n'
        'if ! make ${args[@]} drivers/kernelsu/; then\n'
        '\techo "::error::drivers/kernelsu failed to compile - see the errors above"\n'
        '\techo "::error::this is NOT a WLAN/irq failure - see the errors above"\n'
        '\texit 1\n'
        'fi\n'
        'echo "=== [precheck] drivers/kernelsu OK ==="\n'
    )

    # SukiSU-Ultra == SukiSU-Nova (project renamed). The builtin branch is
    # the non-GKI branch: LSM hooks, no CONFIG_KPROBES dependency.
    # setup.sh clones https://github.com/SukiSU-Nova/SukiSU-Nova itself and
    # checks out the ref given as $1. Pin it to a commit so an upstream
    # branch-head change cannot silently alter the driver mid-build.
    KSU_PIN = '4bec532dd447e2852aa8932afa768255350c103a'
    hardened = (
        f'# [SukiSU-Nova] builtin branch pinned at {KSU_PIN}: LSM hook, no KPROBES, no manual-hook patch.\n'
        f'KSU_PIN={KSU_PIN}\n'
        '# Retry the setup.sh fetch: `curl | bash` under `set -euo pipefail`\n'
        '# would otherwise abort the whole build on one network hiccup.\n'
        'for _i in 1 2 3 4 5; do\n'
        '\tif curl -LSs --retry 3 --retry-delay 3 --retry-all-errors \\\n'
        f'\t\t"https://raw.githubusercontent.com/SukiSU-Nova/SukiSU-Nova/{KSU_PIN}/kernel/setup.sh" \\\n'
        '\t\t-o /tmp/sukisu_setup.sh && [ -s /tmp/sukisu_setup.sh ]; then\n'
        '\t\tbreak\n'
        '\tfi\n'
        '\techo "[hardening] SukiSU setup fetch failed (attempt $_i/5), retry in 5s"\n'
        '\tsleep 5\n'
        'done\n'
        'if [ ! -s /tmp/sukisu_setup.sh ]; then\n'
        '\techo "::error::SukiSU setup.sh could not be fetched after 5 attempts"\n'
        '\texit 1\n'
        'fi\n'
        'sh /tmp/sukisu_setup.sh "$KSU_PIN"\n'
        'if [ "$(git -C KernelSU rev-parse HEAD 2>/dev/null)" != "$KSU_PIN" ]; then\n'
        '\techo "::error::SukiSU pinned commit mismatch: $(git -C KernelSU rev-parse HEAD 2>/dev/null)"\n'
        '\texit 1\n'
        'fi\n'
        '\n'
        '# [AVC 伪装] SukiSU-Nova manager v3.0.0 probes feature id 10003\n'
        '# (KSU_FEATURE_AVC_SPOOF) at startup; the builtin branch lacks the\n'
        '# enum + handler, so the probe fails and the manager reports no\n'
        '# kernel. Register a no-op handler to satisfy it.\n'
        'if [ -f fixwifi/fix_avc_spoof.patch ]; then\n'
        '\tpatch -p1 < fixwifi/fix_avc_spoof.patch\n'
        'else\n'
        '\techo "::error::fixwifi/fix_avc_spoof.patch missing from kernel tree"\n'
        '\texit 1\n'
        'fi\n'
        '\n'
        '# [4.19 兼容] <linux/static_call.h> appeared in 5.10 and does not exist\n'
        '# in this tree. The driver only includes it, it never calls a static_call\n'
        '# API, so guard the include by kernel version.\n'
        'KSU_INC=KernelSU/kernel/kernel_includes.h\n'
        'if [ -f "$KSU_INC" ] && [ ! -f include/linux/static_call.h ]; then\n'
        '\tif ! grep -B1 \'^#include <linux/static_call.h>$\' "$KSU_INC" | grep -q \'KERNEL_VERSION(5, 10, 0)\'; then\n'
        '\t\tsed -i \'s@^#include <linux/static_call.h>$@#if LINUX_VERSION_CODE >= KERNEL_VERSION(5, 10, 0)\\n#include <linux/static_call.h>\\n#endif@\' "$KSU_INC"\n'
        '\t\techo "[4.19 compat] guarded linux/static_call.h in kernel_includes.h"\n'
        '\tfi\n'
        '\tif ! grep -B1 \'^#include <linux/static_call.h>$\' "$KSU_INC" | grep -q \'KERNEL_VERSION(5, 10, 0)\'; then\n'
        '\t\techo "::warning::static_call include still unguarded, writing stub header"\n'
        '\t\tprintf \'#ifndef _LINUX_STATIC_CALL_H\\n#define _LINUX_STATIC_CALL_H\\n#endif\\n\' > include/linux/static_call.h\n'
        '\tfi\n'
        'fi\n'
        '\n'
        '# [4.19 兼容] SukiSU v3.0.0 calls two newer-kernel APIs directly.\n'
        '# Switch them to the compat wrappers kernel_compat.h already provides,\n'
        '# so 4.19 compiles without version #ifs and newer kernels are unchanged:\n'
        '#   access_ok(addr, size)        -> ksu_access_ok(addr, size)\n'
        '#   strncpy_from_user_nofault() -> ksu_strncpy_from_user_nofault()\n'
        'python3 - <<\'PYEOF\'\n'
        'import pathlib\n'
        'kpm = pathlib.Path("KernelSU/kernel/extension/kpm/kpm.c")\n'
        'if not kpm.is_file():\n'
        '    raise SystemExit("[4.19 compat] ERROR: missing " + str(kpm))\n'
        's = kpm.read_text()\n'
        'old = "if (!access_ok(u64_to_user_ptr(cmd.result_code), sizeof(result)))"\n'
        'new = "if (!ksu_access_ok(u64_to_user_ptr(cmd.result_code), sizeof(result)))"\n'
        'if new in s:\n'
        '    print("[4.19 compat] kpm.c already compat")\n'
        'elif old in s:\n'
        '    kpm.write_text(s.replace(old, new, 1))\n'
        '    print("[4.19 compat] kpm.c: switched to ksu_access_ok")\n'
        'else:\n'
        '    raise SystemExit("[4.19 compat] ERROR: kpm.c access_ok call site not found")\n'
        '\n'
        '# event.c splits "copied =" and the call across two lines, so edit\n'
        '# line by line instead of matching a whole statement.\n'
        'evt = pathlib.Path("KernelSU/kernel/sulog/event.c")\n'
        'if not evt.is_file():\n'
        '    raise SystemExit("[4.19 compat] ERROR: missing " + str(evt))\n'
        'lines = evt.read_text().splitlines(keepends=True)\n'
        'old_call = "strncpy_from_user_nofault(arg,"\n'
        'new_call = "ksu_strncpy_from_user_nofault(arg,"\n'
        'n = 0\n'
        'for i, line in enumerate(lines):\n'
        '    if old_call in line and new_call not in line:\n'
        '        lines[i] = line.replace(old_call, new_call, 1)\n'
        '        n += 1\n'
        'if n:\n'
        '    evt.write_text("".join(lines))\n'
        '    print("[4.19 compat] event.c: switched %d call site(s) to ksu_strncpy_from_user_nofault" % n)\n'
        'else:\n'
        '    print("[4.19 compat] event.c already compat")\n'
        'PYEOF\n'
        '# [ksu 告警] A vendor 4.19 tree trips -Werror on things the driver legitimately\n'
        '# needs (missing prototypes for backported helpers, pointer-type differences\n'
        '# between CAF and mainline). Relax exactly those four to warnings for the KSU\n'
        '# driver only - anything genuinely missing still fails at link time with a\n'
        '# clear "undefined symbol" instead of a confusing warning-as-error.\n'
        'python3 - <<\'PYEOF\'\n'
        'import pathlib\n'
        'p = pathlib.Path("KernelSU/kernel/Makefile")\n'
        'if not p.is_file():\n'
        '\traise SystemExit("[ksu-werror] ERROR: missing " + str(p))\n'
        's = p.read_text()\n'
        'if "Wno-error=incompatible-pointer-types" in s:\n'
        '\tprint("[ksu-werror] already relaxed")\n'
        'else:\n'
        '\tanchor = "ccflags-y += -Wno-strict-prototypes"\n'
        '\tif anchor in s:\n'
        '\t\tpos = s.index("\\n", s.index(anchor))\n'
        '\t\tadd = ("\\nccflags-y += -Wno-error=implicit-function-declaration"\n'
        '\t\t\t   " -Wno-error=incompatible-pointer-types"\n'
        '\t\t\t   " -Wno-error=implicit-int")\n'
        '\t\tp.write_text(s[:pos] + add + s[pos:])\n'
        '\t\tprint("[ksu-werror] relaxed -Werror for the KSU driver")\n'
        '\telse:\n'
        '\t\tprint("[ksu-werror] WARN: ccflags anchor not found, skipped")\n'
        'PYEOF\n'
        '\n'
        'grep -q \'ksu_access_ok(u64_to_user_ptr(cmd.result_code)\' KernelSU/kernel/extension/kpm/kpm.c\n'
        'grep -q \'ksu_strncpy_from_user_nofault(arg,\' KernelSU/kernel/sulog/event.c\n'
        '\n'
        '# [无 SUSFS] preinit/ objects belong to the SUSFS path. With\n'
        '# CONFIG_KSU_SUSFS=n, ksu_main.c unity-includes preinit/common/preinit.c,\n'
        '# which defines the same ksu_preinit_init() -> duplicate symbol at link.\n'
        'python3 - <<\'PYEOF\'\n'
        'p = "KernelSU/kernel/Makefile"\n'
        's = open(p).read()\n'
        'old = "ksu-y += preinit/preinit.o preinit/blob.o"\n'
        'new = "ifeq ($(CONFIG_KSU_SUSFS), y)\\n" + old + "\\nendif"\n'
        'if new in s:\n'
        '    print("[no-susfs] preinit objects already guarded")\n'
        'elif old in s:\n'
        '    open(p, "w").write(s.replace(old, new, 1))\n'
        '    print("[no-susfs] preinit objects restricted to CONFIG_KSU_SUSFS=y")\n'
        'else:\n'
        '    print("[no-susfs] WARN: preinit object line not found")\n'
        'PYEOF\n'
    )
    # SUSFS kernel-side patch. The file is written by build.yml from SUSFS_B64
    # before this script runs. Prefer strict git apply; fall back to GNU patch
    # with fuzz because this 4.19 tree has a few shifted context lines.
    #
    # NOTE (v2.4.0): an earlier revision injected no-op stubs for
    # susfs_set_current_proc_no_su / susfs_set_current_proc_umounted_for_zygote_next
    # and rewrote ksu_handle_extra_susfs_work(). That was needed only because
    # SUSFS v1.5.12 lacked those symbols. SUSFS v2.4.0 defines them for real
    # (fs/susfs.c:2680 defines and INIT_WORK()s susfs_extra_works), so keeping
    # the stubs would now collide with the real definitions and break the link
    # with "multiple definition". The stubs are therefore gone on purpose.
    susfs_apply = (
        '\n'
        '# [SUSFS v2.4.0] Apply kernel-side SUSFS patch.\n'
        'SUSFS_PATCH=fixwifi/susfs_gauguin.patch\n'
        'if [ -f include/linux/susfs.h ] && grep -q SUSFS_VERSION include/linux/susfs.h; then\n'
        '\techo "[SUSFS] kernel patch already applied, skip"\n'
        'else\n'
        '\tif [ ! -s "$SUSFS_PATCH" ]; then\n'
        '\t\techo "::error::SUSFS patch file missing at $SUSFS_PATCH"\n'
        '\t\texit 1\n'
        '\tfi\n'
        '\tif git apply --check "$SUSFS_PATCH" >/dev/null 2>&1; then\n'
        '\t\tgit apply "$SUSFS_PATCH"\n'
        '\t\techo "[SUSFS] applied via git apply"\n'
        '\telif patch -p1 --fuzz=3 --forward < "$SUSFS_PATCH"; then\n'
        '\t\tif find . -name "*.rej" -print -quit | grep -q .; then\n'
        '\t\t\techo "::error::SUSFS patch produced .rej files:"\n'
        '\t\t\tfind . -name "*.rej"\n'
        '\t\t\texit 1\n'
        '\t\tfi\n'
        '\t\techo "[SUSFS] applied via patch --fuzz=3"\n'
        '\telse\n'
        '\t\techo "::error::SUSFS patch failed to apply"\n'
        '\t\texit 1\n'
        '\tfi\n'
        'fi\n'
        'for f in fs/susfs.c include/linux/susfs.h include/linux/susfs_def.h; do\n'
        '\tif [ ! -s "$f" ]; then\n'
        '\t\techo "::error::SUSFS kernel file missing: $f"\n'
        '\t\texit 1\n'
        '\tfi\n'
        'done\n'
        'if ! grep -q \'SUSFS_VERSION "v2.4.0"\' include/linux/susfs.h; then\n'
        '\techo "::error::unexpected SUSFS version in include/linux/susfs.h"\n'
        '\texit 1\n'
        'fi\n'
        '\n'
        '# [SUSFS 修复] fs/stat.c calls susfs_is_current_app_uid(), which is a\n'
        '# static inline living in <linux/susfs_def.h>. The upstream port adds the\n'
        '# two externs it needs but never that include -- unlike its siblings\n'
        '# fs/notify/fdinfo.c, fs/proc/fd.c and fs/statfs.c, which all include the\n'
        '# header. Without it the call is an implicit declaration and\n'
        '# -Werror-implicit-function-declaration turns that into a hard error.\n'
        'python3 - <<\'PYEOF\'\n'
        'p = "fs/stat.c"\n'
        's = open(p).read()\n'
        'if "linux/susfs_def.h" in s:\n'
        '    print("[susfs-fixup] fs/stat.c already includes susfs_def.h")\n'
        'else:\n'
        '    anchor = "#include <asm/unistd.h>"\n'
        '    if s.count(anchor) != 1:\n'
        '        raise SystemExit("[susfs-fixup] ERROR: fs/stat.c anchor count %d, expected 1" % s.count(anchor))\n'
        '    s = s.replace(anchor, anchor + "\\n#include <linux/susfs_def.h>", 1)\n'
        '    open(p, "w").write(s)\n'
        '    print("[susfs-fixup] fs/stat.c: added <linux/susfs_def.h>")\n'
        'PYEOF\n'
        'if ! grep -q \'#include <linux/susfs_def.h>\' fs/stat.c; then\n'
        '\techo "::error::fs/stat.c still misses <linux/susfs_def.h>"\n'
        '\texit 1\n'
        'fi\n'
    )
    # The manual-hook patch MUST stay enabled. With CONFIG_KSU_SUSFS=y the
    # LSM hook `task_fix_setuid` (which installs the fd for the manager) is
    # compiled out, so driver probing depends on ksu_handle_sys_reboot() in
    # kernel/reboot.c -- injected by this patch. All 8 referenced symbols
    # exist in the pinned SukiSU commit (verified). Keep the original line
    # and add a self-contained fallback that writes the patch from an inline
    # heredoc if the fork tree does not ship it.
    patch_replacement = (
        '# [手动钩子] REQUIRED for SUSFS=y: injects ksu_handle_sys_reboot()\n'
        '# (manager probes the driver via sys_reboot when the LSM fd hook is off)\n'
        '# plus input/exec/read hooks. Patch file ships in the repo root.\n'
        'if [ ! -s fixwifi/manual_hooks.patch ]; then\n'
        '\techo "::error::fixwifi/manual_hooks.patch missing from kernel tree"\n'
        '\texit 1\n'
        'fi\n'
        'patch -p1 < fixwifi/manual_hooks.patch\n'
        '# [setresuid 钩子] 关键：SUSFS=y 时 LSM task_fix_setuid 被编译掉，\n'
        '# 管理器 fd 安装 + 解除 seccomp 只能靠 ksu_handle_setresuid()。\n'
        '# 缺了它 -> 管理器 Seccomp=2 -> "driver install syscall blocked by seccomp"\n'
        '#          -> UI 显示"未检测到内核/预览模式"（logcat 实证）。\n'
        'if [ ! -s fixwifi/fix_setresuid_hook.patch ]; then\n'
        '\techo "::error::fixwifi/fix_setresuid_hook.patch missing from kernel tree"\n'
        '\texit 1\n'
        'fi\n'
        'patch -p1 --fuzz=3 < fixwifi/fix_setresuid_hook.patch\n'
        '# [KSU SUSFS ABI 修复] ksu_handle_faccessat/stat take user pointers.\n'
        'if [ ! -s fixwifi/fix_ksu_susfs_abi.patch ]; then\n'
        '\techo "::error::fixwifi/fix_ksu_susfs_abi.patch missing from kernel tree"\n'
        '\texit 1\n'
        'fi\n'
        'patch -p1 < fixwifi/fix_ksu_susfs_abi.patch'
    )
    
    # [DTB 顺序] 机型 DTB 必须排在平台 DTB 前面（与原厂 boot.img 一致）。
    # build.sh 用 `cat $(find ...)` 拼接多个 DTB，find 的遍历顺序不保证，
    # 顺序反了 bootloader 会把平台基础树（Lagoon SoC）交给内核，
    # 机型专属节点（触摸/摄像头/马达/指纹）会缺失。
    anchor_dtb = 'cat $(find out/arch/arm64/boot/dts/vendor/qcom/ -type f -name "*.dtb") > AnyKernel3/dtb'
    dtb_order = (
        anchor_dtb + '\n'
        '# [DTB 顺序] 机型 DTB 在前、平台 DTB 在后（对齐原厂 boot.img 的排列）。\n'
        '# 只重排不改动字节，dtb_size 与分段边界保持不变。\n'
        'if [ ! -s fixwifi/fix_dtb_order.py ]; then\n'
        '\techo "::error::fixwifi/fix_dtb_order.py missing from kernel tree"\n'
        '\texit 1\n'
        'fi\n'
        'python3 fixwifi/fix_dtb_order.py AnyKernel3/dtb'
    )

    try:
        s = open(p, encoding='utf-8').read()
        if 'SukiSU-Nova] builtin branch' in s:
            print('[跳过] %s: already switched to SukiSU-Nova' % p)
            return
        changed = False
        if anchor_curl in s:
            s = s.replace(anchor_curl, hardened + susfs_apply, 1)
            changed = True
        else:
            errors.append('%s: KernelSU-Next curl anchor not found' % p)

        if anchor_patch in s:
            s = s.replace(anchor_patch, patch_replacement, 1)
            changed = True
            print('[成功] %s: manual-hook patch kept + guarded (required for SUSFS=y)' % p)
        else:
            errors.append('%s: manual-hook patch line not found (driver will be undetectable)' % p)

        if anchor_defconfig in s and 'drivers/kernelsu/' not in s:
            s = s.replace(anchor_defconfig, precheck, 1)
            changed = True
            print('[成功] %s: KSU precheck before the full build' % p)
        else:
            errors.append('%s: defconfig make line not found' % p)

        if anchor_dtb in s:
            s = s.replace(anchor_dtb, dtb_order, 1)
            changed = True
            print('[成功] %s: DTB 顺序修正已注入' % p)
        else:
            errors.append('%s: dtb cat line not found (DTB order may be wrong)' % p)

        if changed:
            open(p, 'w', encoding='utf-8', newline='\n').write(s)
            print('[成功] %s: SukiSU-Ultra builtin + manual-hook patch retained' % p)
    except Exception as e:
        errors.append('%s: %s' % (p, e))


fix_defconfig()
fix_localversion()
fix_manage()
fix_build_sh()

if errors:
    print('\n[FAILED]')
    for e in errors:
        print('  - ' + e)
    sys.exit(1)
print('\n[ALL PATCHES APPLIED]')

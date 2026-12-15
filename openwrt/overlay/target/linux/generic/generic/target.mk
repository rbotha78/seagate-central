# SPDX-License-Identifier: GPL-2.0-only
#
# The single "generic" subtarget for the Seagate Central (CNS3420)
# target. Board-level settings (ARCH, FEATURES, CPU_TYPE, kernel) live
# in the parent Makefile; device-specific settings live in
# ../image/seagate-central.mk.

BOARDNAME:=Generic
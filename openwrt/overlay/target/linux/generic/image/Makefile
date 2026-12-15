# SPDX-License-Identifier: GPL-2.0-only
#
# Image build for the Seagate Central (Cavium CNS3420) target.
# Replaces the upstream minimal generic image/Makefile; layered in by
# scripts/build.sh. Device definitions live in seagate-central.mk.

include $(TOPDIR)/rules.mk
include $(INCLUDE_DIR)/image.mk

include seagate-central.mk

$(eval $(call BuildImage))
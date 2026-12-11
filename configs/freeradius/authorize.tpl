# ---- ISP LAB KIT test subscribers (prepended to mods-config/files/authorize) ----
# BNG Blaster sessions: sub1@lab, sub2@lab, ... (pattern from lab.conf PPPOE_USER_FMT)
DEFAULT User-Name =~ "^sub[0-9]+@lab$", Cleartext-Password := "@@SUB_PASS@@"
	Mikrotik-Rate-Limit = "20M/50M",
	Acct-Interim-Interval = 300

# Linux pppd client in the subsim VM
@@PPPOE_TEST_USER@@ Cleartext-Password := "@@SUB_PASS@@"
	Mikrotik-Rate-Limit = "20M/50M",
	Acct-Interim-Interval = 300

# A "non-payment" subscriber: lands in address-list lab-locked on the MikroTik so you can
# test the captive helper path (only 10.60.0.40:9080 allowed) without the real panel.
locked1@lab Cleartext-Password := "@@SUB_PASS@@"
	Mikrotik-Address-List = "lab-locked"
# ---- end ISP LAB KIT ----

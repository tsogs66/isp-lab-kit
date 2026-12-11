#!/usr/bin/env python3
"""Pull the REAL pfSense helper functions out of fetched RELENG_2_7_2 sources into the mock dir.
usage: extract-real.py <dir with xmlparse.inc util.inc config.lib.inc>"""
import shutil, sys, os
S = sys.argv[1]
H = os.path.dirname(os.path.abspath(__file__))
shutil.copy(os.path.join(S, "xmlparse.inc"), os.path.join(H, "real-xmlparse.inc"))

def grab(path, first, last, header):
    src = open(path).read().split("\n")
    a = [i for i, l in enumerate(src) if l.startswith("function " + first)][0]
    e = [i for i, l in enumerate(src) if l.startswith("function " + last)][0]
    while not src[e].startswith("}"):
        e += 1
    return "<?php\n/* " + header + " */\n" + "\n".join(src[a:e + 1]) + "\n"

open(os.path.join(H, "real-util-paths.inc"), "w").write(
    grab(os.path.join(S, "util.inc"), "array_get_path", "array_del_path",
         "REAL array_*_path helpers, verbatim from pfSense RELENG_2_7_2 src/etc/inc/util.inc"))
open(os.path.join(H, "real-config-paths.inc"), "w").write(
    grab(os.path.join(S, "config.lib.inc"), "config_get_path", "config_del_path",
         "REAL config_*_path wrappers, verbatim from RELENG_2_7_2 config.lib.inc"))

# g_has / g_get from globals.inc (the $g accessors write_config() relies on)
g = open(os.path.join(S, "globals.inc")).read().split("\n")
a = [i for i, l in enumerate(g) if l.startswith("function g_has")][0]
b = [i for i, l in enumerate(g) if l.startswith("function g_get")][0]
while not g[b].startswith("}"):
    b += 1
open(os.path.join(H, "real-globals-fns.inc"), "w").write(
    "<?php\n/* REAL g_has/g_get, verbatim from RELENG_2_7_2 globals.inc */\n" + "\n".join(g[a:b + 1]) + "\n")

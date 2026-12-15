"""The generated Proxmox script is checked by running it against stub `pct` and `qm` commands that only log their arguments."""
import os
import re
import shutil
import stat
import subprocess

import pytest
import yaml

from topolab import blueprint, pvescript, stackplan, stacks
from topolab.cli import main
from topolab.design import VLANS

pytestmark = pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX shell")


def stubs(tmp_path, existing=()):
    b = tmp_path / "bin"
    b.mkdir()
    log = tmp_path / "calls.log"
    for tool in ("pct", "qm"):
        p = b / tool
        p.write_text("#!/bin/sh\n"
                     f'if [ "$1" = status ]; then case " {" ".join(map(str, existing))} " in *" $2 "*) exit 0;; *) exit 1;; esac; fi\n'
                     f'echo "{tool} $*" >> {log}\n')
        p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return b, log


def run(script, tmp_path, existing=()):
    b, log = stubs(tmp_path, existing)
    f = tmp_path / "s.sh"
    f.write_text(script)
    r = subprocess.run(["sh", str(f)], env={"PATH": f"{b}:/usr/bin:/bin"}, capture_output=True, text=True)
    return r, (log.read_text().splitlines() if log.exists() else [])


def test_syntax_for_every_profile(tmp_path):
    for n in stackplan.PROFILES:
        f = tmp_path / f"{n}.sh"
        f.write_text(pvescript.build(stackplan.profile_services(n)))
        r = subprocess.run(["sh", "-n", str(f)], capture_output=True, text=True)
        assert r.returncode == 0, (n, r.stderr)


def test_runs_against_stubs_and_creates_each_guest_once(tmp_path):
    ids = stackplan.profile_services("homelab")
    r, calls = run(pvescript.build(ids), tmp_path)
    assert r.returncode == 0, r.stderr
    plan = stackplan.plan(ids)
    creates = [c for c in calls if " create " in c]
    assert len(creates) == len(plan.guests)
    vm = {g.name: g for g in plan.guests}
    ids_ = blueprint.vmids(plan.services)
    nc = next(c for c in creates if c.startswith(f"pct create {ids_['nextcloud']} "))
    g = vm["nextcloud"]
    assert f"--cores {g.cores}" in nc and f"--memory {g.ram_mb}" in nc and "--unprivileged 1" in nc and "--hostname nextcloud" in nc
    assert f"tag={VLANS['service'][0]}" in nc and re.search(r"ip=10\.60\.0\.\d+/24,gw=10\.60\.0\.1", nc)
    tn = next(c for c in creates if c.startswith(f"qm create {ids_['pbs']} "))
    assert "--name pbs" in tn and f"--memory {vm['pbs'].ram_mb}" in tn and "virtio" in tn


def test_existing_ids_are_skipped(tmp_path):
    ids = stackplan.profile_services("nas")
    plan = stackplan.plan(ids)
    vmids = blueprint.vmids(plan.services)
    taken = vmids["truenas"]
    r, calls = run(pvescript.build(ids), tmp_path, existing=[taken])
    assert r.returncode == 0 and f"{taken} (truenas) already exists, skipping" in r.stdout
    assert not any(c.startswith(f"qm create {taken} ") for c in calls)
    assert any(c.startswith(f"qm create {vmids['pbs']} ") for c in calls)


def test_iso_is_attached_only_when_set(tmp_path):
    ids = ["truenas"]
    plain, calls = run(pvescript.build(ids), tmp_path)
    assert not any(" --ide2 " in c for c in calls)
    s = pvescript.build(ids).replace('ISO_TRUENAS=""', 'ISO_TRUENAS="local:iso/t.iso"')
    sub = tmp_path / "b"
    sub.mkdir()
    _, calls2 = run(s, sub)
    assert any("--ide2 local:iso/t.iso,media=cdrom" in c and "order=ide2;scsi0" in c for c in calls2)


def test_gpu_vm_gets_uefi_and_a_passthrough_hint():
    s = pvescript.build(["gpu-vm"])
    assert "--machine q35 --bios ovmf" in s and "--hostpci0" in s and "IOMMU" in s


def test_routers_are_left_out_with_a_note_and_docker_guests_are_vms():
    s = pvescript.build(["pfsense", "grafana", "toolbox"])
    assert "Not created here: pfsense" in s and "qm create" in s and "docker-host" in s and "pct create" in s
    assert "pfsense (" not in s.split("Not created here")[1].split("\n\n")[1]
    assert "docker-lab" in pvescript.build(["juice-shop", "kali"])


def test_vmids_are_unique_and_match_the_blueprint():
    for n in stackplan.PROFILES:
        ids = stackplan.profile_services(n)
        m = blueprint.vmids(stackplan.plan(ids).services)
        assert len(set(m.values())) == len(m), n
        guests = {g.name for g in stackplan.plan(ids).guests}
        assert guests - set(m) <= {i for i in stackplan.plan(ids).services if i in ("pfsense", "opnsense", "vyos", "routeros-chr", "frr")}, n


def test_quoting_of_custom_values():
    s = pvescript.build(["samba"], storage="my store", bridge="vmbr 1", template="a b")
    assert "STORAGE='my store'" in s and "BRIDGE='vmbr 1'" in s and "CT_TEMPLATE='a b'" in s


def test_cli_and_labs_api(tmp_path, capsys):
    assert main(["stack", "script", "nas", "--storage", "tank"]) == 0
    assert "STORAGE=tank" in capsys.readouterr().out
    out = tmp_path / "x.sh"
    assert main(["stack", "script", "ai", "--remove", "gpu-vm", "-o", str(out)]) == 0 and "comfyui" in out.read_text()
    assert main(["stack", "script", "zzz"]) == 2
    from topolab import webapi
    r = webapi.labs_build({"labs": ["homelab"]})
    assert r["script"].startswith("#!/bin/sh") and "pct create" in r["script"]

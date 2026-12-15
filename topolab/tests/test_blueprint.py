from topolab import blueprint, stackplan
from topolab.cli import main


def test_arc_limit_leaves_room_for_guests():
    assert blueprint.arc_limit_gb(64, 20) == 32            # capped at half the RAM
    assert blueprint.arc_limit_gb(64, 55) == 7             # what is left after guests and 2 GB
    assert blueprint.arc_limit_gb(16, 30) == 2             # never below 2 GB


def test_vmids_are_unique_and_outside_the_lab_range():
    ids = stackplan.profile_services("ultimate")
    m = blueprint.vmids(ids)
    assert len(set(m.values())) == len(m)
    assert all(800 <= v < 9000 for v in m.values())
    assert "grafana" not in m and "docker-host" in m


def test_blueprint_covers_nas_remote_access_and_hardening():
    txt = blueprint.build(stackplan.profile_services("ultimate"), 128, 32, 8000)
    for want in ("## 2. NAS and backup", "tank/nas/home", "passed through", "3-2-1", "## 5. Remote access", "WireGuard", "Tailscale",
                 "8006", "DNAT-RISKY-PORT", "## 7. Hardening checklist", "Honest status", "| 800 |"):
        assert want in txt, want
    assert "do not fit" not in txt


def test_blueprint_follows_the_profile():
    txt = blueprint.build(stackplan.profile_services("security"), 64, 16, 2000)
    assert "## 2. NAS and backup" not in txt and "Add a VPN" in txt
    small = blueprint.build(stackplan.profile_services("ultimate"), 16, 4, 200)
    assert "do not fit this host" in small


def test_script_is_text_with_the_zfs_limit_and_pools():
    sc = blueprint.host_script(stackplan.profile_services("ultimate"), 64)
    assert sc.startswith("#!/bin/sh") and "NOT RUN BY topolab" in sc
    assert "zfs_arc_max=" in sc and "zfs create" in sc and "pvesh create /pools --poolid nas" in sc
    assert "zfs create" not in blueprint.host_script(stackplan.profile_services("minimal"), 64)


def test_cli(capsys, tmp_path):
    assert main(["blueprint", "nas", "--ram-gb", "32"]) == 0 and "tank/nas" in capsys.readouterr().out
    assert main(["blueprint", "--script"]) == 0 and "zfs_arc_max" in capsys.readouterr().out
    out = tmp_path / "b.md"
    assert main(["blueprint", "remote", "-o", str(out)]) == 0 and "Remote access" in out.read_text()
    assert main(["blueprint", "zzz"]) == 2

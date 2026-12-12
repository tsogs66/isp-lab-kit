from pathlib import Path

from topolab.cli import main
from topolab.proxmox import PveSettings

ROOT = Path(__file__).parent.parent


def test_example_proxmox_settings_parse():
    s = PveSettings.load(ROOT / "examples" / "proxmox.example.yaml")
    assert s.vmid_base == 9800 and s.mgmt_bridge == "vmbr0" and s.vm_templates == {}


def test_proxmox_cli_plan_and_dry_run(capsys):
    ex = str(ROOT / "examples" / "isp-lab.topology.yaml")
    assert main(["proxmox", "plan", ex]) == 0
    assert "13 guests" in capsys.readouterr().out
    assert main(["proxmox", "run", ex, "bng-dies", "--dry-run", "--settle", "0"]) in (0, 1)
    out = capsys.readouterr().out
    assert "DRY RUN" in out and "pct stop" in out and "pct start" in out


def test_proxmox_cli_prepare_needs_bridge(capsys):
    assert main(["proxmox", "prepare", "--dry-run"]) == 2
    assert "mgmt_bridge" in capsys.readouterr().err


def test_main_module_exists():
    assert (ROOT / "src" / "topolab" / "__main__.py").exists()

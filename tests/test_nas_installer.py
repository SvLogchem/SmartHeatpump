"""Draait nas/install.sh met nagebootste Proxmox-commando's."""
import base64
import hashlib
import io
import os
import re
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

NAS = Path(__file__).resolve().parent.parent / "nas"

pytestmark = pytest.mark.skipif(
    os.name != "posix" or shutil.which("openssl") is None or os.uname().machine != "x86_64",
    reason="alleen op x86_64 Linux",
)

IMAGE = b"nep-image"
MOCKS = {
    "qm": """echo "qm $*" >> "$LOG"
if [[ $1 == guest ]]; then echo '{ "exitcode" : 0, "out-data" : "'"$GAST_STATUS"'\\n" }'; fi""",
    "pvesm": """echo "pvesm $*" >> "$LOG"
case $1 in
  status) echo 'Name Type Status Total Used Available %'
          echo 'local-lvm lvmthin active 1048576000 0 1048576000 0.00%' ;;
  path) echo "$SNIPPETS/${2##*/}" ;;
esac""",
    "pvesh": """case $2 in
  /cluster/nextid) echo '"100"' ;;
  /storage/local) echo '{"content":"iso,vztmpl,backup","path":"/var/lib/vz"}' ;;
esac""",
    "curl": """uit=""; for ((i=1;i<=$#;i++)); do [[ ${!i} == -o ]] && { j=$((i+1)); uit=${!j}; }; done
if [[ -n $uit ]]; then printf 'nep-image' > "$uit"; else echo "$SOM *ubuntu-26.04-server-cloudimg-amd64.img"; fi""",
}
CONF = """
VM_ID=987654 VM_NAAM=nas GEHEUGEN_MB=8192 OPSLAG=local-lvm DATA_SCHIJF="" DATA_OPSLAG=local-lvm DATA_GB=500
BACKUP_SCHIJF="" BRUG=lo IP_ADRES=192.168.1.50/24 GATEWAY=192.168.1.1 TIJDZONE=Europe/Amsterdam
NAS_GEBRUIKER=nas NAS_WACHTWOORD='ge heim$"x'"'"'9' MQTT_HOST="" DOORGAAN=ja
"""


@pytest.fixture
def draai(tmp_path):
    if os.geteuid() != 0 and subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode:
        pytest.skip("root nodig")
    for naam, inhoud in MOCKS.items():
        p = tmp_path / "bin" / naam
        p.parent.mkdir(exist_ok=True)
        p.write_text("#!/usr/bin/env bash\n" + inhoud + "\n")
        p.chmod(0o755)
    (tmp_path / "snippets").mkdir()

    def _draai(extra="", status="klaar", som=None):
        (tmp_path / "nas.conf").write_text(CONF + extra)
        env = {
            "PATH": f"{tmp_path}/bin:{os.environ['PATH']}",
            "LOG": f"{tmp_path}/log",
            "SNIPPETS": f"{tmp_path}/snippets",
            "GAST_STATUS": status,
            "SOM": som or hashlib.sha256(IMAGE).hexdigest(),
            "NAS_CACHE": f"{tmp_path}/cache",
            "NAS_WACHT_POGINGEN": "2",
            "NAS_WACHT_SECONDEN": "0",
        }
        cmd = [] if os.geteuid() == 0 else ["sudo", "-n"]
        cmd += ["env", *(f"{k}={v}" for k, v in env.items()), "bash", str(NAS / "install.sh"), f"{tmp_path}/nas.conf"]
        r = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        log = tmp_path / "log"
        return r, log.read_text() if log.exists() else ""

    _draai.map = tmp_path
    return _draai


def test_maakt_vm_en_ruimt_geheimen_op(draai):
    r, log = draai()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "import-from=" in log and ".qcow2" in log
    assert "--ipconfig0 ip=192.168.1.50/24,gw=192.168.1.1" in log
    assert "--scsi1 local-lvm:500,serial=nasdata" in log
    assert "pvesm set local --content iso,vztmpl,backup,snippets" in log
    assert log.index("qm start") < log.index("qm set 987654 --delete cicustom")
    assert "ge heim" not in log and "--cipassword $6$" in log
    assert not list((draai.map / "snippets").iterdir())
    assert "http://192.168.1.50:2283" in r.stdout


def test_pakket_bevat_alles_en_wachtwoord_overleeft(draai):
    r, _ = draai(status="")  # VM antwoordt niet: de snippet blijft dan staan
    assert r.returncode == 1 and "antwoordt niet" in r.stderr
    snippet = draai.map / "snippets" / "nas-987654.yaml"
    assert snippet.stat().st_mode & 0o077 == 0
    b64 = re.search(r"content: (\S+)", subprocess.run(["cat", str(snippet)] if os.geteuid() == 0 else ["sudo", "cat", str(snippet)],
                                                      capture_output=True, text=True).stdout).group(1)
    with tarfile.open(fileobj=io.BytesIO(base64.b64decode(b64))) as tar:
        assert {"./setup.sh", "./bin/nas-backup", "./systemd/nas-backup.timer"} <= set(tar.getnames())
        conf = tar.extractfile("./nas.conf").read().decode()
    uit = subprocess.run(["bash", "-c", conf + '\nprintf %s "$NAS_WACHTWOORD"'], capture_output=True, text=True).stdout
    assert uit == "ge heim$\"x'9"


@pytest.mark.parametrize("extra, melding", [
    ("DATA_GB=5000", "vrij"),
    ("DATA_GB=980", "nodig"),
    ("DATA_SCHIJF=/dev/sda", "by-id"),
    ("NAS_WACHTWOORD=kort", "te kort"),
    ("IP_ADRES=192.168.1.50", "ongeldig IP"),
    ("NAS_GEBRUIKER=root", "gebruikersnaam"),
    ("DOORGAAN=nee", "niets gewijzigd"),
])
def test_weigert_foute_invoer(draai, extra, melding):
    r, log = draai(extra)
    assert r.returncode == 1 and melding in r.stderr
    assert "qm create" not in log


def test_weigert_beschadigd_image(draai):
    r, log = draai(som="0" * 64)
    assert r.returncode == 1 and "controlegetal" in r.stderr
    assert "qm create" not in log


def test_fout_in_vm_wordt_gemeld(draai):
    r, _ = draai(status="mislukt bij: Immich ophalen en starten")
    assert r.returncode == 1 and "Immich ophalen" in r.stderr

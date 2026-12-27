#!/usr/bin/env bash
# Maakt op een Proxmox-host een NAS-VM: Samba-shares + Immich (fototijdlijn, gezichts- en objectherkenning)
# + koppeling met Home Assistant. Draai dit als root op de Proxmox-host zelf.
#
# Alle vragen zijn ook vooraf te beantwoorden met een bestand: ./install.sh nas.conf (zie nas.conf.voorbeeld).
set -Eeuo pipefail

HIER=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
IMAGE_BASIS=https://cloud-images.ubuntu.com/releases/resolute/release
IMAGE_NAAM=ubuntu-26.04-server-cloudimg-amd64.img
CACHE=${NAS_CACHE:-/var/lib/vz/template/cache}
WACHT_POGINGEN=${NAS_WACHT_POGINGEN:-360}   # x 10 seconden
WACHT_SECONDEN=${NAS_WACHT_SECONDEN:-10}

stap() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
waarschuw() { printf '\033[1;33mLet op:\033[0m %s\n' "$*"; }
fout() { printf '\033[1;31mFout:\033[0m %s\n' "$*" >&2; exit 1; }

# vraag VARIABELE "tekst" "standaard": slaat over als de variabele al gezet is (ook als die leeg is)
vraag() {
  local naam=$1 tekst=$2 standaard=${3-} antwoord
  [[ -v $naam ]] && return 0
  [[ -t 0 ]] || fout "$naam ontbreekt in het configuratiebestand"
  read -rp "$tekst${standaard:+ [$standaard]}: " antwoord
  printf -v "$naam" '%s' "${antwoord:-$standaard}"
}

vraag_geheim() {
  local naam=$1 tekst=$2 een twee
  [[ -v $naam ]] && return 0
  [[ -t 0 ]] || fout "$naam ontbreekt in het configuratiebestand"
  while :; do
    read -rsp "$tekst: " een; echo
    read -rsp "Nogmaals: " twee; echo
    [[ $een == "$twee" ]] && break
    echo "De wachtwoorden zijn niet gelijk."
  done
  printf -v "$naam" '%s' "$een"
}

# Een fysieke schijf wordt in de VM geformatteerd. Daarom alleen een lege schijf, of een schijf die
# eerder door deze installer is aangemaakt (herkenbaar aan het label): die houdt zijn inhoud.
controleer_schijf() {
  local schijf=$1 label=$2 echt gebruik signatuur
  [[ $schijf == /dev/disk/by-id/* ]] || fout "$schijf: geef het pad onder /dev/disk/by-id/ op (sdX kan na een herstart wisselen)"
  [[ -b $schijf ]] || fout "$schijf bestaat niet"
  echt=$(readlink -f "$schijf")
  [[ $(lsblk -dnro TYPE "$echt") == disk ]] || fout "$schijf is geen hele schijf"
  gebruik=$(lsblk -nro MOUNTPOINTS "$echt" | tr -d '[:space:]')
  [[ -z $gebruik ]] || fout "$schijf is in gebruik op de Proxmox-host ($gebruik)"
  # ook andere by-id-namen van dezelfde schijf meenemen
  local alias
  for alias in "$echt" /dev/disk/by-id/*; do
    [[ $(readlink -f "$alias") == "$echt" ]] || continue
    if grep -rqsF -- "$alias" /etc/pve/qemu-server /etc/pve/lxc; then
      fout "$schijf is al aan een andere VM of container gekoppeld"
    fi
  done
  if [[ $(blkid -p -s LABEL -o value "$echt" || true) == "$label" ]]; then
    echo "$schijf is eerder door deze installer gebruikt; de inhoud blijft behouden."
    return 0
  fi
  signatuur=$(wipefs --noheadings "$echt")
  if [[ -n $signatuur || $(lsblk -nro NAME "$echt" | wc -l) -gt 1 ]]; then
    fout "$schijf is niet leeg. Er wordt niets gewist. Zet de gegevens eerst veilig en maak de schijf zelf leeg (Proxmox: Disks > Wipe Disk)."
  fi
}

[[ $EUID -eq 0 ]] || fout "draai dit script als root"
for c in qm pvesm pvesh; do
  command -v "$c" >/dev/null || fout "'$c' niet gevonden. Draai dit script op de Proxmox-host zelf, niet in een VM of container."
done
[[ $(uname -m) == x86_64 ]] || fout "alleen x86_64 wordt ondersteund"

if [[ $# -gt 0 ]]; then
  [[ -r $1 ]] || fout "$1 is niet leesbaar"
  # shellcheck disable=SC1090
  source "$1"
fi

stap "Instellingen"
vraag VM_ID "Nummer van de nieuwe VM" "$(pvesh get /cluster/nextid | tr -d '"')"
[[ $VM_ID =~ ^[1-9][0-9]{2,8}$ ]] || fout "ongeldig VM-nummer: $VM_ID"
[[ ! -e /etc/pve/qemu-server/$VM_ID.conf && ! -e /etc/pve/lxc/$VM_ID.conf ]] || fout "nummer $VM_ID is al in gebruik"
vraag VM_NAAM "Naam van de NAS in het netwerk" nas
[[ $VM_NAAM =~ ^[a-zA-Z0-9]([a-zA-Z0-9-]{0,13}[a-zA-Z0-9])?$ ]] || fout "naam: alleen letters, cijfers en streepjes, maximaal 15 tekens"

echo; echo "Geheugen van deze machine: $(free -g | awk '/^Mem:/{print $2" GB totaal, "$7" GB beschikbaar"}')"
vraag GEHEUGEN_MB "Geheugen voor de NAS in MB (Immich: minimaal 6144, aanbevolen 8192)" 8192
[[ $GEHEUGEN_MB =~ ^[0-9]+$ && $GEHEUGEN_MB -ge 4096 ]] || fout "geef minstens 4096 MB op"
(( GEHEUGEN_MB >= 6144 )) || waarschuw "Immich vraagt minimaal 6 GB. Zet met minder geheugen de herkenning (machine learning) uit in Immich."
KERNEN=${KERNEN:-$(( $(nproc) < 4 ? $(nproc) : 4 ))}
[[ $KERNEN =~ ^[1-9][0-9]*$ ]] || fout "ongeldig aantal KERNEN: $KERNEN"

echo; echo "Beschikbare Proxmox-opslag:"; pvesm status -content images
vraag OPSLAG "Opslag voor de systeemschijf (40 GB, liefst SSD)" local-lvm
opslag_vrij_gb() { pvesm status -content images | awk -v n="$1" '$1==n && $3=="active"{print int($6/1048576)}'; }
VRIJ=$(opslag_vrij_gb "$OPSLAG")
[[ -n $VRIJ ]] || fout "opslag '$OPSLAG' bestaat niet, is niet actief of kan geen VM-schijven bevatten"

echo; echo "Fysieke schijven:"; lsblk -dno NAME,SIZE,MODEL,TRAN
echo "Paden:"; find /dev/disk/by-id -type l ! -name '*-part*' ! -name 'wwn-*' ! -name 'dm-*' ! -name 'lvm-*' -printf '  %p -> %l\n' 2>/dev/null | sort || true
vraag DATA_SCHIJF "Eigen fysieke schijf voor foto's en bestanden (/dev/disk/by-id/..., leeg = virtuele schijf)" ""
if [[ -n $DATA_SCHIJF ]]; then
  controleer_schijf "$DATA_SCHIJF" nasdata
  NODIG=40
else
  vraag DATA_OPSLAG "Opslag voor foto's en bestanden" "$OPSLAG"
  vraag DATA_GB "Grootte in GB" 500
  [[ $DATA_GB =~ ^[1-9][0-9]*$ ]] || fout "ongeldige grootte: $DATA_GB"
  VRIJ_DATA=$(opslag_vrij_gb "$DATA_OPSLAG")
  [[ -n $VRIJ_DATA ]] || fout "opslag '$DATA_OPSLAG' is niet bruikbaar"
  NODIG=40
  if [[ $DATA_OPSLAG == "$OPSLAG" ]]; then NODIG=$((40 + DATA_GB)); fi
  (( DATA_GB <= VRIJ_DATA )) || fout "$DATA_OPSLAG heeft $VRIJ_DATA GB vrij, gevraagd: $DATA_GB GB"
fi
(( NODIG <= VRIJ )) || fout "$OPSLAG heeft $VRIJ GB vrij, nodig: $NODIG GB"

vraag BACKUP_SCHIJF "Tweede fysieke schijf voor de nachtelijke back-up (/dev/disk/by-id/..., leeg = geen)" ""
if [[ -n $BACKUP_SCHIJF ]]; then
  controleer_schijf "$BACKUP_SCHIJF" nasbackup
  [[ -z $DATA_SCHIJF || $(readlink -f "$BACKUP_SCHIJF") != $(readlink -f "$DATA_SCHIJF") ]] || fout "gebruik voor de back-up een andere schijf dan voor de gegevens"
else
  waarschuw "zonder back-upschijf ben je bij een defecte schijf je foto's kwijt."
fi

BRUG=${BRUG:-vmbr0}
[[ -d /sys/class/net/$BRUG ]] || fout "netwerkbrug $BRUG bestaat niet (zet BRUG in het configuratiebestand)"
vraag IP_ADRES "Vast IP-adres met masker, bijv. 192.168.1.50/24 (of dhcp)" dhcp
if [[ $IP_ADRES == dhcp ]]; then
  IPCONFIG=ip=dhcp
else
  [[ $IP_ADRES =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}/[0-9]{1,2}$ ]] || fout "ongeldig IP-adres: $IP_ADRES (vergeet /24 niet)"
  vraag GATEWAY "Gateway (IP van je router)" "$(ip -4 route show default | awk '{print $3; exit}')"
  [[ $GATEWAY =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || fout "ongeldige gateway: $GATEWAY"
  IPCONFIG="ip=$IP_ADRES,gw=$GATEWAY"
fi

TIJDZONE=${TIJDZONE:-$(timedatectl show -p Timezone --value 2>/dev/null || echo Europe/Amsterdam)}
vraag NAS_GEBRUIKER "Gebruikersnaam voor de NAS" nas
[[ $NAS_GEBRUIKER =~ ^[a-z][a-z0-9_-]{0,30}$ && ! $NAS_GEBRUIKER =~ ^(root|homeassistant|ubuntu|daemon|bin|sys|backup|admin|sudo|users|docker)$ ]] \
  || fout "ongeldige of gereserveerde gebruikersnaam: $NAS_GEBRUIKER"
vraag_geheim NAS_WACHTWOORD "Wachtwoord voor de NAS (minstens 8 tekens)"
(( ${#NAS_WACHTWOORD} >= 8 )) || fout "wachtwoord is te kort (minstens 8 tekens)"

echo; echo "Home Assistant: met een MQTT-broker verschijnen schijfruimte, back-up en Immich-status vanzelf als sensoren."
vraag MQTT_HOST "IP-adres van de MQTT-broker (vaak dat van Home Assistant, leeg = overslaan)" ""
if [[ -n $MQTT_HOST ]]; then
  MQTT_POORT=${MQTT_POORT:-1883}
  vraag MQTT_GEBRUIKER "MQTT-gebruiker" ""
  if [[ -n $MQTT_GEBRUIKER ]]; then vraag_geheim MQTT_WACHTWOORD "MQTT-wachtwoord"; fi
fi

stap "Overzicht"
cat <<INFO
  VM            $VM_ID ($VM_NAAM), $KERNEN kernen, $GEHEUGEN_MB MB
  Systeem       40 GB op $OPSLAG
  Gegevens      ${DATA_SCHIJF:-${DATA_GB:-} GB op ${DATA_OPSLAG:-}}
  Back-up       ${BACKUP_SCHIJF:-geen}
  Netwerk       $IPCONFIG via $BRUG
  MQTT          ${MQTT_HOST:-niet gebruikt}
INFO
vraag DOORGAAN "VM aanmaken? (ja/nee)" nee
[[ $DOORGAAN == ja ]] || fout "gestopt, er is niets gewijzigd"

stap "Ubuntu-image ophalen en controleren"
mkdir -p "$CACHE"
# .qcow2: Proxmox leidt het formaat af van de extensie
IMAGE=$CACHE/nas-ubuntu-26.04.qcow2
SOM=$(curl -fsSL "$IMAGE_BASIS/SHA256SUMS" | awk -v n="*$IMAGE_NAAM" '$2==n{print $1}')
[[ $SOM =~ ^[0-9a-f]{64}$ ]] || fout "controlegetal van het image niet gevonden"
if ! echo "$SOM  $IMAGE" | sha256sum -c --status 2>/dev/null; then
  curl -fL --progress-bar -o "$IMAGE.deel" "$IMAGE_BASIS/$IMAGE_NAAM"
  echo "$SOM  $IMAGE.deel" | sha256sum -c --status || { rm -f "$IMAGE.deel"; fout "controlegetal van het image klopt niet"; }
  mv "$IMAGE.deel" "$IMAGE"
fi

stap "Installatiepakket voor de VM maken"
umask 077
WERK=$(mktemp -d)
trap 'rm -rf "$WERK"' EXIT
cp -r "$HIER/guest" "$WERK/guest"
{
  for v in VM_NAAM TIJDZONE NAS_GEBRUIKER NAS_WACHTWOORD MQTT_HOST MQTT_POORT MQTT_GEBRUIKER MQTT_WACHTWOORD; do
    printf '%s=%q\n' "$v" "${!v-}"
  done
  printf 'BACKUP=%s\n' "$([[ -n $BACKUP_SCHIJF ]] && echo ja || echo nee)"
} > "$WERK/guest/nas.conf"

# Snippets zijn nodig om cloud-init een eigen script mee te geven.
CONTENT=$(pvesh get /storage/local --output-format json | grep -oP '"content"\s*:\s*"\K[^"]+' || true)
[[ -n $CONTENT ]] || fout "opslag 'local' niet gevonden; die is nodig voor de cloud-init-snippet"
if [[ ,$CONTENT, != *,snippets,* ]]; then
  echo "Inhoudstype 'snippets' aanzetten op opslag 'local'."
  pvesm set local --content "$CONTENT,snippets"
fi
SNIPPET_ID=local:snippets/nas-$VM_ID.yaml
SNIPPET=$(pvesm path "$SNIPPET_ID")
mkdir -p "$(dirname "$SNIPPET")"
{
  echo '#cloud-config'
  echo 'write_files:'
  echo '  - path: /root/nas.tgz'
  echo "    permissions: '0600'"
  echo '    encoding: b64'
  echo "    content: $(tar -C "$WERK/guest" --owner=0 --group=0 -cz . | base64 -w0)"
  echo 'runcmd:'
  echo '  - [bash, -c, "umask 077; mkdir -p /opt/nas && tar -xzf /root/nas.tgz -C /opt/nas && rm /root/nas.tgz && bash /opt/nas/setup.sh"]'
} > "$SNIPPET"

stap "VM $VM_ID aanmaken"
trap 'rm -rf "$WERK"; rm -f "$SNIPPET"' EXIT
trap 'echo "Aanmaken is mislukt. Controleer VM $VM_ID; verwijderen kan met: qm destroy $VM_ID" >&2' ERR
printf '%s' "$NAS_WACHTWOORD" > "$WERK/wachtwoord"
HASH=$(openssl passwd -6 -stdin < "$WERK/wachtwoord")   # het leesbare wachtwoord komt zo niet in de VM-configuratie
qm create "$VM_ID" --name "$VM_NAAM" --description "NAS met Immich en Samba (SmartHeatpump/nas)" \
  --ostype l26 --cpu host --cores "$KERNEN" --memory "$GEHEUGEN_MB" --balloon 0 \
  --scsihw virtio-scsi-single --net0 "virtio,bridge=$BRUG" --agent enabled=1 --onboot 1 --serial0 socket \
  --scsi0 "$OPSLAG:0,import-from=$IMAGE,discard=on,ssd=1,iothread=1" --boot order=scsi0 \
  --ide2 "$OPSLAG:cloudinit" --ipconfig0 "$IPCONFIG" --ciuser "$NAS_GEBRUIKER" --cipassword "$HASH" \
  --cicustom "vendor=$SNIPPET_ID"
qm resize "$VM_ID" scsi0 40G
if [[ -n ${SSH_SLEUTELS-} ]]; then qm set "$VM_ID" --sshkeys "$SSH_SLEUTELS"; fi
# Aan het serienummer herkent de VM welke schijf waarvoor is.
if [[ -n $DATA_SCHIJF ]]; then
  qm set "$VM_ID" --scsi1 "$DATA_SCHIJF,serial=nasdata,backup=0,iothread=1"
else
  qm set "$VM_ID" --scsi1 "$DATA_OPSLAG:$DATA_GB,serial=nasdata,discard=on,iothread=1"
fi
if [[ -n $BACKUP_SCHIJF ]]; then
  qm set "$VM_ID" --scsi2 "$BACKUP_SCHIJF,serial=nasbackup,backup=0,iothread=1"
fi
qm start "$VM_ID"
trap - ERR

stap "Installatie in de VM (duurt meestal 10 tot 30 minuten)"
in_vm() { qm guest exec "$VM_ID" -- "$@" 2>/dev/null; }
VORIGE=""; STATUS=""
for ((i = 0; i < WACHT_POGINGEN; i++)); do
  STATUS=$(in_vm cat /var/lib/nas/installatie | grep -oP '"out-data"\s*:\s*"\K[^"\\]*' || true)
  if [[ -n $STATUS && $STATUS != "$VORIGE" ]]; then echo "  $STATUS"; VORIGE=$STATUS; fi
  case $STATUS in klaar|mislukt*) break ;; esac
  sleep "$WACHT_SECONDEN"
done
if [[ -z $STATUS ]]; then
  trap 'rm -rf "$WERK"' EXIT   # de VM heeft de snippet misschien nog nodig
  fout "de VM antwoordt niet. Bekijk de console van VM $VM_ID. Verwijder na afloop zelf $SNIPPET (bevat wachtwoorden) en doe: qm set $VM_ID --delete cicustom"
fi
# De snippet bevat wachtwoorden en is niet meer nodig; zonder deze regel zou de VM er bij elke start om vragen.
qm set "$VM_ID" --delete cicustom
[[ $STATUS == klaar ]] || fout "installatie in de VM: $STATUS. Log in op de VM en bekijk /var/log/nas-setup.log. Opnieuw proberen: sudo bash /opt/nas/setup.sh"

ADRES=${IP_ADRES%/*}
if [[ $ADRES == dhcp ]]; then
  ADRES=$(in_vm hostname -I | grep -oP '"out-data"\s*:\s*"\K[0-9.]+' || true)
  ADRES=${ADRES:-$VM_NAAM.local}
fi
stap "Klaar"
cat <<INFO
  Foto's (Immich)   http://$ADRES:2283      <- open dit nu: de eerste die zich aanmeldt wordt beheerder
  Bestanden         \\\\$ADRES\\bestanden   (Mac: smb://$ADRES/bestanden)
  Beheer            ssh $NAS_GEBRUIKER@$ADRES

  Wachtwoord van de share 'homeassistant':  ssh $NAS_GEBRUIKER@$ADRES sudo cat /etc/nas/homeassistant-share
  Vervolgstappen: zie nas/README.md
INFO

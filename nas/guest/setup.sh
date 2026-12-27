#!/usr/bin/env bash
# Draait eenmalig in de VM (via cloud-init) en mag veilig opnieuw worden uitgevoerd.
set -Eeuo pipefail
HIER=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
mkdir -p /var/lib/nas /etc/nas
STATUS=/var/lib/nas/installatie
STAP=begin
exec > >(tee -a /var/log/nas-setup.log) 2>&1
chmod 600 /var/log/nas-setup.log
stap() { STAP=$*; echo "$*" > "$STATUS"; echo "==> $*"; }
trap 'echo "mislukt bij: $STAP" > "$STATUS"; echo "MISLUKT bij: $STAP (regel $LINENO)"' ERR
stop() { echo "$*"; false; }

if [[ -f $HIER/nas.conf ]]; then
  install -m 600 "$HIER/nas.conf" /etc/nas/nas.conf
  rm "$HIER/nas.conf"
fi
# shellcheck disable=SC1091
source /etc/nas/nas.conf
export DEBIAN_FRONTEND=noninteractive

stap "pakketten installeren"
apt-get update
apt-get install -y qemu-guest-agent
systemctl start qemu-guest-agent || true   # zonder QEMU-kanaal (test) start hij niet
apt-get install -y docker.io docker-compose-v2 samba avahi-daemon rsync mosquitto-clients jq curl openssl
timedatectl set-timezone "$TIJDZONE"

# koppel SERIENUMMER LABEL MAP: formatteert alleen een schijf zonder enige inhoud
koppel() {
  local serie=$1 label=$2 map=$3 schijf="" d inhoud
  for d in /sys/block/sd*; do
    if grep -qas -- "$serie" "$d/device/vpd_pg80"; then schijf=/dev/${d##*/}; fi
  done
  [[ -n $schijf ]] || stop "schijf $serie niet gevonden"
  if [[ $(blkid -p -s LABEL -o value "$schijf" || true) != "$label" ]]; then
    inhoud=$(wipefs --noheadings "$schijf")
    [[ -z $inhoud ]] || stop "$schijf is niet leeg en wordt niet geformatteerd: $inhoud"
    mkfs.ext4 -q -m 1 -L "$label" "$schijf"
  fi
  mkdir -p "$map"
  if ! grep -q "^LABEL=$label " /etc/fstab; then
    echo "LABEL=$label $map ext4 defaults,noatime,nofail,x-systemd.device-timeout=30s 0 2" >> /etc/fstab
    systemctl daemon-reload
  fi
  mountpoint -q "$map" || mount "$map"
}
stap "schijven klaarmaken"
koppel nasdata nasdata /srv/nas
if [[ $BACKUP == ja ]]; then koppel nasbackup nasbackup /mnt/backup; fi

# Zonder gegevensschijf mogen Docker en Samba niet starten: anders schrijven ze ongemerkt op de systeemschijf.
for dienst in docker smbd; do
  mkdir -p "/etc/systemd/system/$dienst.service.d"
  printf '[Unit]\nRequiresMountsFor=/srv/nas\n' > "/etc/systemd/system/$dienst.service.d/nas.conf"
done
systemctl daemon-reload

stap "gedeelde mappen instellen"
id "$NAS_GEBRUIKER" >/dev/null 2>&1 || useradd -m -s /bin/bash "$NAS_GEBRUIKER"
id homeassistant >/dev/null 2>&1 || useradd -M -s /usr/sbin/nologin homeassistant
install -d -o "$NAS_GEBRUIKER" -g "$NAS_GEBRUIKER" -m 750 /srv/nas/bestanden /srv/nas/fotos
install -d -o homeassistant -g homeassistant -m 750 /srv/nas/homeassistant
install -d -m 700 /srv/nas/immich /srv/nas/systeem
[[ -s /etc/nas/homeassistant-share ]] || (umask 077; openssl rand -hex 12 > /etc/nas/homeassistant-share)
HA_WACHTWOORD=$(cat /etc/nas/homeassistant-share)
if [[ -n $NAS_WACHTWOORD ]]; then
  printf '%s\n%s\n' "$NAS_WACHTWOORD" "$NAS_WACHTWOORD" | smbpasswd -s -a "$NAS_GEBRUIKER"
fi
printf '%s\n%s\n' "$HA_WACHTWOORD" "$HA_WACHTWOORD" | smbpasswd -s -a homeassistant
cat > /etc/samba/smb.conf <<SMB
[global]
  workgroup = WORKGROUP
  server string = $VM_NAAM
  server role = standalone server
  server min protocol = SMB2
  map to guest = never
  load printers = no
  disable spoolss = yes
  log file = /var/log/samba/log.%m
  max log size = 1000
  # nette samenwerking met macOS
  vfs objects = catia fruit streams_xattr
  fruit:metadata = stream
  fruit:model = MacSamba

[bestanden]
  comment = Bestanden
  path = /srv/nas/bestanden
  valid users = $NAS_GEBRUIKER
  read only = no
  create mask = 0640
  directory mask = 0750

[fotos]
  comment = Bestaande fotomappen (zichtbaar in de Immich-tijdlijn)
  path = /srv/nas/fotos
  valid users = $NAS_GEBRUIKER
  read only = no
  create mask = 0640
  directory mask = 0750

[homeassistant]
  comment = Back-ups van Home Assistant
  path = /srv/nas/homeassistant
  valid users = homeassistant
  read only = no
  create mask = 0640
  directory mask = 0750
SMB
testparm -s /etc/samba/smb.conf >/dev/null
systemctl enable smbd
systemctl restart smbd

stap "Immich ophalen en starten"
mkdir -p /opt/immich
cd /opt/immich
if [[ ! -f .env ]]; then
  URL=https://github.com/immich-app/immich/releases/latest/download
  curl -fsSL --retry 5 -o docker-compose.yml "$URL/docker-compose.yml"
  curl -fsSL --retry 5 -o voorbeeld.env "$URL/example.env"
  VERSIE=$(sed -n 's/^IMMICH_VERSION=//p' voorbeeld.env)
  [[ -n $VERSIE ]] || stop "geen Immich-versie gevonden"
  (umask 077; cat > .env.nieuw <<ENV
UPLOAD_LOCATION=/srv/nas/immich
DB_DATA_LOCATION=/opt/immich/postgres
TZ=$TIJDZONE
IMMICH_VERSION=$VERSIE
DB_PASSWORD=$(openssl rand -hex 24)
DB_USERNAME=postgres
DB_DATABASE_NAME=immich
ENV
  )
  mv .env.nieuw .env
fi
# Alleen onze toevoeging; docker-compose.yml blijft het officiële bestand van Immich.
cat > docker-compose.override.yml <<'YML'
services:
  immich-server:
    volumes:
      - /srv/nas/fotos:/mnt/fotos:ro
YML
systemctl enable docker
systemctl start docker
for poging in 1 2 3; do
  docker compose pull -q && break
  [[ $poging -lt 3 ]] || stop "Immich-images ophalen lukt niet"
  sleep 20
done
docker compose up -d

stap "hulpprogramma's en taken instellen"
install -m 755 "$HIER"/bin/nas-* /usr/local/sbin/
install -m 644 "$HIER"/systemd/* /etc/systemd/system/
systemctl daemon-reload
if [[ $BACKUP == ja ]]; then systemctl enable --now nas-backup.timer; fi
if [[ -n $MQTT_HOST ]]; then systemctl enable --now nas-status.timer; fi

stap "wachten tot Immich antwoordt"
for ((i = 0; i < 120; i++)); do
  curl -fs -m 5 http://127.0.0.1:2283/api/server/ping >/dev/null && break
  sleep 5
done
curl -fsS -m 5 http://127.0.0.1:2283/api/server/ping

# Het leesbare NAS-wachtwoord was alleen voor Samba nodig. Wijzigen kan later met: sudo smbpasswd <gebruiker>
sed -i "s/^NAS_WACHTWOORD=.*/NAS_WACHTWOORD=''/" /etc/nas/nas.conf
touch /etc/cloud/cloud-init.disabled   # cloud-init heeft zijn werk gedaan; netwerkinstellingen blijven staan
stap klaar

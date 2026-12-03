#!/bin/bash
# Sammuttaa puhepalvelun: kaikki omat f5fi-puhe-työt, käynnissä olevat ja jonossa odottavat (myös ketjun seuraajat).
# Palvelu saa SIGTERM:n, tekee kesken olevat lauseet valmiiksi ja poistaa osoitetiedoston. Aja missä hakemistossa tahansa:
#   ~/F5-FI-Jooseppi/slurm/stop.sh
# Ketjun (F5SERVE_RESUBMIT=1) pysyvä katkaisu: lisää --ketju, jolloin tehdään myös ~/.f5-palvelu/STOP.
set -euo pipefail

NAME=f5fi-puhe
STATE_DIR=${F5SERVE_STATE_DIR:-$HOME/.f5-palvelu}

if [ "${1:-}" = "--ketju" ]; then
  mkdir -p "$STATE_DIR" && touch "$STATE_DIR/STOP"
  echo "ketju katkaistu: $STATE_DIR/STOP (poista tiedosto, kun haluat ketjun taas käyttöön)"
fi

jobs=$(squeue -h -u "$USER" --name="$NAME" -o "%i %T %M")
if [ -z "$jobs" ]; then
  echo "puhepalvelu ei ole käynnissä eikä jonossa"; exit 0
fi
echo "sammutetaan:"; echo "$jobs" | sed 's/^/  työ /'
scancel --user="$USER" --name="$NAME"

for _ in $(seq 60); do  # Slurm odottaa enintään 30 s ennen kuin tappaa
  [ -z "$(squeue -h -u "$USER" --name="$NAME" -o %i)" ] && { echo "puhepalvelu sammui, GPU vapautui"; exit 0; }
  sleep 1
done
echo "työ on yhä listalla. Tarkista: squeue -u $USER --name=$NAME"; exit 1

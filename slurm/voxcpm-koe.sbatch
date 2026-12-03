#!/bin/bash
#SBATCH --job-name=voxcpm-koe
#SBATCH --partition=interactive
#SBATCH --gres=gpu:a30:1
#SBATCH --cpus-per-task=4
#SBATCH --mem=32G
#SBATCH --time=02:00:00
#SBATCH --output=%x-%j.log
#
# Kuuntelukoe GPU:lla: samat repliikit F5:llä (palvelun koodi) ja VoxCPM2:lla kahdella tavalla (scripts/voxcpm_koe.py).
# Aja repositorion juuresta, kun slurm/voxcpm-install.sbatch on valmis:
#   sbatch slurm/voxcpm-koe.sbatch
# Tulokset: ~/voxcpm/tulokset/<pvm>_voxcpm2/ (WAV-tiedostot, tulos.json, gpumuisti.txt). Ei kosketa puhepalveluun.
# Asetukset: KOE (kansion nimi), VOXCPM_HOME, F5_HOME, F5_ENV, VOIKKO_PREFIX, KOE_EXTRA (lisävalitsimet VoxCPM:lle).
set -euo pipefail

F5_HOME=${F5_HOME:-${SLURM_SUBMIT_DIR:-$HOME/F5-FI-Jooseppi}}
F5_ENV=${F5_ENV:-$F5_HOME/.env-lehmus}
VOX=${VOXCPM_HOME:-$HOME/voxcpm}
VOIKKO_PREFIX=${VOIKKO_PREFIX:-$HOME/voikko}
KOE=${KOE:-$(date +%Y-%m-%d)_voxcpm2}
OUT="$VOX/tulokset/$KOE"

for f in "$F5_ENV/bin/python" "$F5_HOME/slurm/voices.json" "$VOX/env/bin/python" "$VOX/VoxCPM2"; do
  [ -e "$f" ] || { echo "puuttuu: $f (asennus: slurm/install.sbatch ja slurm/voxcpm-install.sbatch)"; exit 1; }
done
mkdir -p "$OUT"

export VOIKKO_LIB_DIR="$VOIKKO_PREFIX/lib" VOIKKO_DICT_DIR="$VOIKKO_PREFIX/lib/voikko"
export HF_HUB_OFFLINE=1 WANDB_MODE=disabled OMP_NUM_THREADS=${SLURM_CPUS_PER_TASK:-4}

echo "työ ${SLURM_JOB_ID:-?} solmulla $(hostname), GPU: $(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader | head -1)"
echo "tulokset: $OUT"

# GPU-muisti sekunnin välein: unix-aika ja käytetty muisti (MiB). Kuuntelusivu poimii kunkin moottorin huipun.
( while :; do echo "$(date +%s) $(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | head -1)"; sleep 1; done ) \
  > "$OUT/gpumuisti.txt" &
SMI=$!
trap 'kill $SMI 2>/dev/null' EXIT

# F5 käyttää omaa Hugging Face -välimuistiaan (vokooderi), VoxCPM2 kokeen kansiota: HF_HOME vain VoxCPM:lle
"$F5_ENV/bin/python" "$F5_HOME/scripts/voxcpm_koe.py" --engines f5 --out "$OUT"
# shellcheck disable=SC2086
HF_HOME="$VOX/hf" "$VOX/env/bin/python" "$F5_HOME/scripts/voxcpm_koe.py" --engines voxcpm-viite voxcpm-jatko \
  --model "$VOX/VoxCPM2" --out "$OUT" ${KOE_EXTRA:-}

kill $SMI 2>/dev/null || true
# yksi pieni paketti kotihakemistoon: OnDemandissa Files -> Home Directory -> Download
tar czf "$HOME/$KOE.tar.gz" -C "$VOX/tulokset" "$KOE"
echo; echo "valmis: $OUT"
echo "paketti: ~/$KOE.tar.gz ($(du -h "$HOME/$KOE.tar.gz" | cut -f1)). Lataa se Macille ja aja Rooliharjoittelussa:"
echo "  .venv/bin/python tools/kuuntelukoe.py sivu ~/Downloads/$KOE.tar.gz"

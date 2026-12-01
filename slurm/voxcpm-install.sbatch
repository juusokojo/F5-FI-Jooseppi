#!/bin/bash
#SBATCH --job-name=voxcpm-asennus
#SBATCH --partition=interactive
#SBATCH --cpus-per-task=4
#SBATCH --mem=16G
#SBATCH --time=01:30:00
#SBATCH --output=%x-%j.log
#
# VoxCPM2-kokeen asennus laskentasolmulla, erilleen F5:stä: ympäristö, paketit ja painot kansioon ~/voxcpm.
# Aja repositorion juuresta:
#   module load conda
#   sbatch slurm/voxcpm-install.sbatch
# Vie noin 10-15 Gt (painot noin 5 Gt). Pois: rm -rf ~/voxcpm
# Asetukset: VOXCPM_HOME (~/voxcpm), VOXCPM_VERSION (2.0.3, sama kuin Macin kokeessa), PIP_EXTRA (kuten install.sh).
set -euo pipefail

VOX=${VOXCPM_HOME:-$HOME/voxcpm}
VERSION=${VOXCPM_VERSION:-2.0.3}
REPO=openbmb/VoxCPM2
NEED_GB=15
PIP_EXTRA=${PIP_EXTRA:-}
mkdir -p "$VOX"
say() { printf '\n== %s\n' "$*"; }

say "1/5 levytila"
free_gb=$(df -Pk "$VOX" | awk 'NR==2 {print int($4 / 1048576)}')
used_gb=$(du -sk "$VOX" | awk '{print int($1 / 1048576)}')
echo "vapaana $free_gb Gt, kansiossa $VOX jo $used_gb Gt"
if [ $((free_gb + used_gb)) -lt $NEED_GB ]; then
  echo "liian vähän tilaa: tarvitaan noin $NEED_GB Gt. Vapauta tilaa tai aseta VOXCPM_HOME toiselle levylle."; exit 1
fi

# kaikki välimuistit kokeen kansioon, jotta kotihakemistoon ei jää gigoja ja rm -rf poistaa kaiken
export PIP_NO_CACHE_DIR=1 HF_HOME="$VOX/hf" CONDA_PKGS_DIRS="$VOX/conda-pkgs"

say "2/5 Python 3.12 -ympäristö: $VOX/env"
if [ ! -x "$VOX/env/bin/python" ]; then
  if ! command -v conda >/dev/null 2>&1 && type module >/dev/null 2>&1; then
    set +u; module load conda; set -u
  fi
  command -v conda >/dev/null 2>&1 || { echo "conda ei löydy. Aja ensin: module load conda"; exit 1; }
  conda create -y -p "$VOX/env" -c conda-forge --override-channels python=3.12 pip
fi

say "3/5 paketit: voxcpm==$VERSION"
# shellcheck disable=SC2086  # PIP_EXTRA is meant to split into words
"$VOX/env/bin/python" -m pip install $PIP_EXTRA "voxcpm==$VERSION" soundfile huggingface_hub
"$VOX/env/bin/python" -m pip freeze > "$VOX/freeze.txt"
rm -rf "$VOX/conda-pkgs"

say "4/5 painot: $REPO -> $VOX/VoxCPM2"
"$VOX/env/bin/python" -c "
from huggingface_hub import snapshot_download
snapshot_download('$REPO', local_dir='$VOX/VoxCPM2')
"

say "5/5 tarkistus"
"$VOX/env/bin/python" -c "
import torch, voxcpm
from importlib.metadata import version
print('torch', torch.__version__, 'CUDA', torch.version.cuda, '| voxcpm', version('voxcpm'))
"
du -sh "$VOX"/* 2>/dev/null
df -h "$VOX"
echo; echo "valmis. Seuraavaksi: sbatch slurm/voxcpm-koe.sbatch"

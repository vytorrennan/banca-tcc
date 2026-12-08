#!/usr/bin/env bash
# Cria os dois ambientes virtuais e qualifica a máquina (sembench doctor).
# Requer Python 3.12 (python3.12 no PATH, ou o gerenciador uv) e FFmpeg com libopus e FLAC.
source "$(dirname "${BASH_SOURCE[0]}")/comum.sh"

if command -v python3.12 >/dev/null; then
  CRIAR() { python3.12 -m venv "$1"; }
elif command -v uv >/dev/null; then
  CRIAR() { uv venv -q --seed -p 3.12 "$1"; }
else
  echo "Instale o Python 3.12 (ou o uv: https://docs.astral.sh/uv/) e rode de novo."; exit 1
fi
command -v ffmpeg >/dev/null || { echo "Instale o FFmpeg (com libopus e FLAC) e rode de novo."; exit 1; }

echo "== Ambiente principal ($RAIZ/.venv): avaliador sembench + v2 + IoRT + granularidade"
[ -x "$PY" ] || CRIAR "$RAIZ/.venv"
"$PY" -m pip install -q --upgrade pip
"$PY" -m pip install -q -r "$AVAL/requirements-cpu.lock"     # versões testadas (inclui torch CPU e Sionna 2.2.0)
"$PY" -m pip install -q --no-deps -e "$AVAL"
"$PY" -m pip install -q -e "$V2[media,test]"
"$PY" -m pip install -q rapidfuzz                             # usado na análise do IoRT

echo "== Ambiente da v1 ($RAIZ/.venv-v1)"
[ -x "$PY1" ] || CRIAR "$RAIZ/.venv-v1"
"$PY1" -m pip install -q --upgrade pip
"$PY1" -m pip install -q -e "$V1[flask]"

mkdir -p "$SAIDA"
echo "== Qualificação da máquina (sembench doctor)"
"$RAIZ/.venv/bin/sembench" doctor --output "$SAIDA/qualificacao.json" >/dev/null
echo "Instalação concluída. Qualificação gravada em $SAIDA/qualificacao.json"

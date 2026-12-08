#!/usr/bin/env bash
# Comparação rápida (cerca de 1 minuto) entre a v2 e as quatro pilhas convencionais
# (Reed-Solomon, LDPC 5G, polar 5G e convolucional, todas com zstd + dicionário), rodando
# o próprio avaliador (sembench develop) em 40 mensagens SMS e 4 canais.
# É uma demonstração de funcionamento, não um resultado: os números da monografia vêm das
# campanhas completas (seção "Conferir os resultados" do manual).
source "$(dirname "${BASH_SOURCE[0]}")/comum.sh"
D="$SAIDA/dados/sms"
mkdir -p "$SAIDA"

if [ ! -f "$D/splits/train.jsonl" ]; then
  "$RAIZ/.venv/bin/sembench" fetch sms --limit 6000 --output "$D" >/dev/null   # ~0,2 MB, UCI SMS Spam Collection
  "$RAIZ/.venv/bin/sembench" split "$D/manifest.jsonl" --output "$D/splits" >/dev/null
fi
head -40 "$D/splits/development.jsonl" > "$D/dev40.jsonl"

(cd "$V2" && "$PY" tools/make_protocol.py --modality text --quick \
   --channels clean,awgn-0,iot-0,packet-loss-10 --output "$SAIDA/protocolo-texto.json" >/dev/null)
"$PY" - "$SAIDA/protocolo-texto.json" "$SAIDA/protocolo-rapido.json" <<'EOF'
import json, sys
c = json.load(open(sys.argv[1]))
manter = {"semcom-text-p-1-r0.5-m1-b1", "semcom-text-p-1-r0.1667-m1-b1",
          "text-zstd_dict-rs-65497d9981", "text-zstd_dict-ldpc5g-c271fd3689",
          "text-zstd_dict-polar5g-f757190c70", "text-zstd_dict-conv-fe24608a24"}
c["profiles"] = [p for p in c["profiles"] if p["id"] in manter]
assert len(c["profiles"]) == 6, [p["id"] for p in c["profiles"]]
json.dump(c, open(sys.argv[2], "w"), indent=1)
EOF

OUT="$SAIDA/comparacao-rapida-$(date +%Y%m%d-%H%M%S)"
"$RAIZ/.venv/bin/sembench" develop --config "$SAIDA/protocolo-rapido.json" \
  --train "$D/splits/train.jsonl" --data "$D/dev40.jsonl" --track text --output "$OUT" >/dev/null 2>&1 || true
[ -f "$OUT/report.md" ] || { echo "A execução falhou; veja $OUT"; exit 1; }
sed -n '1,28p' "$OUT/report.md"
echo; echo "Relatório interativo: $OUT/report.html (abra no navegador)"

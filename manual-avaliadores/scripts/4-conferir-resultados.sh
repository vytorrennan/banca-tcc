#!/usr/bin/env bash
# Recalcula, a partir das saídas brutas congeladas, os resumos citados na monografia e
# compara byte a byte com os arquivos versionados. Não roda nenhuma simulação nova.
source "$(dirname "${BASH_SOURCE[0]}")/comum.sh"
T="$SAIDA/conferencia"
mkdir -p "$T"
falhas=0
confere() {  # confere <descrição> <gerado> <versionado>
  if "$PY" -c "import json,sys; sys.exit(json.load(open(sys.argv[1])) != json.load(open(sys.argv[2])))" "$2" "$3"; then
    echo "  IGUAL      $1"
  else
    echo "  DIFERENTE  $1"; falhas=$((falhas + 1))
  fi
}

echo "== 1. Comparação direta v1 x v2 (GHCN-Daily, desenvolvimento; Seção de resultados v1 x v2)"
G="$V1/bench/sembench-ghcnd"
mkdir -p "$T/v1v2" && cp "$G"/*.json "$T/v1v2/"
"$PY" "$G/analyze.py" "$T/v1v2" > "$T/v1v2/saida.txt"
confere "comparison.json" "$T/v1v2/comparison.json" "$G/comparison.json"

echo "== 2. Ambiente IoRT, rodada final congelada (337 tarefas, 32 casas)"
R="$TCC/projects/iort-home/runs/iort2"
echo "  plan.json: $(sha256sum "$R/plan.json" | cut -c1-16)…  (registrado em FROZEN.txt: $(head -c 16 "$R/FROZEN.txt")…)"
(cd "$TCC/projects/iort-home" && "$PY" v2/analyze.py "$R/fin" --plan "$R/plan.json" --out "$T/iort-summary.json" > "$T/iort-saida.txt")
confere "runs/iort2/summary.json" "$T/iort-summary.json" "$R/summary.json"

echo "== 3. Estudo de granularidade da redundância"
(cd "$TCC/projects/granularity" && "$PY" analyze.py > "$T/granularidade.txt")
git -C "$TCC" diff --quiet -- projects/granularity/results \
  && echo "  IGUAL      results/summary.json (regenerado sem alterações)" \
  || { echo "  DIFERENTE  results/summary.json"; falhas=$((falhas + 1)); }

echo "== 4. Campanhas padronizadas: veredito do próprio avaliador em cada conjunto final"
"$PY" - "$V2/results" <<'EOF'
import json, sys
from pathlib import Path
raiz = Path(sys.argv[1])
for f in sorted(raiz.rglob("claims.json")):
    d = f.parent.relative_to(raiz)
    if not str(d).endswith("final"):
        continue
    c = json.loads(f.read_text())
    blocos = c.get("robustness") or []
    ok = sum(1 for b in blocos if b.get("supported"))
    print(f"  {str(d):36s} blocos de robustez aprovados {ok}/{len(blocos)}"
          f" | status {c.get('status')} | pendências: {len(c.get('reasons', []))}")
    for r in c.get("reasons", []):
        print(f"  {'':36s}   - {r}")
EOF

echo
echo "Saídas em $T. Divergências: $falhas"
[ "$falhas" -eq 0 ]

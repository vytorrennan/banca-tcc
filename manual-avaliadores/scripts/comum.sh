# Variáveis comuns aos scripts do manual. Não execute este arquivo diretamente.
#
# RAIZ é a pasta onde os quatro repositórios foram clonados lado a lado:
#   RAIZ/semantic-communication             (v1, semlink)
#   RAIZ/semantic-communication-v2          (v2, semcom)
#   RAIZ/semantic-communication-evaluation  (avaliador, sembench)
#   RAIZ/tcc                                (ambiente IoRT, estudo de granularidade e este manual)
# Por padrão é a pasta três níveis acima deste script (RAIZ/tcc/manual-avaliadores/scripts).

set -euo pipefail
AQUI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RAIZ="${RAIZ:-$(cd "$AQUI/../../.." && pwd)}"
V1="$RAIZ/semantic-communication"
V2="$RAIZ/semantic-communication-v2"
AVAL="$RAIZ/semantic-communication-evaluation"
TCC="$RAIZ/tcc"
MANUAL="$TCC/manual-avaliadores"
PY="$RAIZ/.venv/bin/python"        # ambiente principal: avaliador + v2 + IoRT + granularidade
PY1="$RAIZ/.venv-v1/bin/python"    # ambiente da v1 (o pacote interno da v1 também se chama semcom)
SAIDA="${SAIDA:-$RAIZ/saida-avaliacao}"

for d in "$V1" "$V2" "$AVAL" "$TCC"; do
  [ -d "$d" ] || { echo "Pasta não encontrada: $d (defina RAIZ=/caminho/da/pasta/com/os/clones)"; exit 1; }
done

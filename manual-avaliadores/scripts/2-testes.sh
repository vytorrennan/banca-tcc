#!/usr/bin/env bash
# Testes automatizados dos três módulos e os dois exemplos de uso.
# Passe --completo para incluir a suíte inteira do avaliador (183 testes, cerca de 8 minutos).
source "$(dirname "${BASH_SOURCE[0]}")/comum.sh"

echo "== v1 (semlink): 22 verificações"
(cd "$V1" && "$PY1" tests/verify_semlink.py | tail -1)

echo "== v2 (semcom): testes unitários"
(cd "$V2" && "$PY" -m pytest tests -q | tail -1)

if [ "${1:-}" = "--completo" ]; then
  echo "== Avaliador (sembench): suíte completa"
  (cd "$AVAL" && "$PY" -m pytest tests -q | tail -1)
fi

echo; echo "== Exemplo de uso da v1"
"$PY1" "$MANUAL/exemplos/exemplo_v1.py"
echo; echo "== Exemplo de uso da v2"
"$PY" "$MANUAL/exemplos/exemplo_v2.py"

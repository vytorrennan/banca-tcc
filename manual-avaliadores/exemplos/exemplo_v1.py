"""Exemplo mínimo da primeira geração (semlink, v1).

Ajusta o codebook a partir de mensagens JSON, codifica uma mensagem, decodifica
sem ruído e depois com bits trocados (canal binário simétrico) e mostra o
escore de significado por campo.

    python exemplo_v1.py
"""

import json

import numpy as np

from semlink import Codec

rng = np.random.default_rng(7)
comodos = ["sala", "cozinha", "quarto", "banheiro", "corredor"]
treino = [
    {"sensor": "temp", "comodo": str(rng.choice(comodos)), "valor": round(float(rng.normal(22, 2)), 1),
     "bateria": int(rng.integers(10, 100)), "ok": bool(rng.random() > 0.1)}
    for _ in range(300)
]
codec = Codec.fit(treino)
msg = {"sensor": "temp", "comodo": "cozinha", "valor": 23.4, "bateria": 81, "ok": True}

corpo = codec.encode(msg)
bruto = json.dumps(msg, separators=(",", ":")).encode()
livro = json.dumps(codec.to_json(), separators=(",", ":"))
print(f"codebook compartilhado: {len(livro)} bytes (hash {codec.hash})")
print(f"mensagem JSON: {len(bruto)} bytes; corpo semântico SCM1: {len(corpo)} bytes")

dm = codec.decode(corpo)
print("sem ruído:", dm.obj, "| significado preservado:", codec.verify(msg, decoded=dm.obj)["meaning"])

print()
for p in (0.01, 0.05, 0.10):
    r = codec.noisy_roundtrip(msg, flip=p, rng=np.random.default_rng(1))
    print(f"BSC p={p:.2f}: recebido={r['received']} | campos corretos {r['fields_ok']}/{r['fields_total']}"
          f" | significado {r['meaning']} | repetição R={r['R']}")

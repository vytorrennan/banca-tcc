"""Exemplo mínimo da segunda geração (semcom, v2).

Treina o modelo semântico com mensagens JSON de exemplo, exporta o estado
compartilhado para o receptor, transmite uma mensagem por um canal AWGN com
modulação BPSK em várias relações sinal-ruído e mostra se o receptor recuperou
a mensagem exata (ou a rejeitou pelo CRC, sem erro silencioso).

    python exemplo_v2.py
"""

import json

import numpy as np

from semcom import Link

rng = np.random.default_rng(7)
comodos = ["sala", "cozinha", "quarto", "banheiro", "corredor"]
treino = [
    {"sensor": "temp", "comodo": str(rng.choice(comodos)), "valor": round(float(rng.normal(22, 2)), 1),
     "bateria": int(rng.integers(10, 100)), "ok": bool(rng.random() > 0.1)}
    for _ in range(300)
]

tx = Link.train(treino, rate=0.5)          # transmissor: aprende o modelo a partir do tráfego
estado = tx.export()                       # estado compartilhado, provisionado uma única vez
rx = Link.restore(estado)                  # receptor: reconstruído só a partir do estado

msg = {"sensor": "temp", "comodo": "cozinha", "valor": 23.4, "bateria": 81, "ok": True}
bruto = json.dumps(msg, separators=(",", ":")).encode()
blocos = tx.send(msg)
usos = sum(len(b) for b in blocos)
print(f"estado compartilhado: {len(estado)} bytes")
print(f"mensagem JSON: {len(bruto)} bytes = {8 * len(bruto)} bits; transmitidos: {usos} usos de canal (BPSK, taxa 1/2)")
print()
print(f"{'Es/N0 (dB)':>10}  {'entregues':>9}  {'rejeitadas (CRC)':>16}  {'erros silenciosos':>17}")
for esn0_db in (6, 2, 0, -2, -4):
    var = 10 ** (-esn0_db / 10) / 2                         # Es = 1, variância real N0/2
    ok = rej = errado = 0
    for _ in range(50):
        recebidos = []
        for b in blocos:
            x = 2.0 * np.asarray(b, float) - 1.0            # BPSK: bit 1 -> +1, bit 0 -> -1
            y = x + rng.normal(0, np.sqrt(var), x.shape)
            recebidos.append(2.0 * y / var)                 # LLR positivo para bit 1
        saida = rx.receive(recebidos, as_bytes=False)
        if saida is None:
            rej += 1
        elif saida == msg:
            ok += 1
        else:
            errado += 1
    print(f"{esn0_db:>10}  {ok:>6}/50  {rej:>16}  {errado:>17}")

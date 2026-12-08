# Manual para a banca examinadora

Material à parte da monografia, conforme orientação: os repositórios da banca ficam públicos só até a defesa, sem divulgação, e o link não vai no texto do TCC.

- `manual.pdf`: o manual para enviar aos avaliadores (fonte em `manual.tex`; compilar com `pdflatex manual.tex` três vezes).
- `scripts/1-instalar.sh`: cria `.venv` (avaliador + v2 + IoRT + granularidade) e `.venv-v1` na pasta que contém os quatro clones.
- `scripts/2-testes.sh`: testes da v1 e da v2 (`--completo` inclui os 183 testes do avaliador) e os dois exemplos.
- `scripts/3-comparacao-rapida.sh`: v2 contra RS, LDPC 5G, polar 5G e convolucional no próprio avaliador, 40 SMS, 4 canais, ~1 min.
- `scripts/4-conferir-resultados.sh`: recalcula os resumos v1×v2, IoRT e granularidade a partir das saídas congeladas e compara com os versionados.
- `exemplos/`: `exemplo_v1.py` e `exemplo_v2.py`.

Os repositórios da banca (`banca-semantic-communication`, `banca-semantic-communication-v2`, `banca-semantic-communication-evaluation`, `banca-tcc`) são clonados lado a lado sem o prefixo `banca-` (ou use `RAIZ=/caminho`). As saídas vão para `saida-avaliacao/` na raiz.

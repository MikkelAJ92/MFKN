# Valg af embedding-model

Status: Dato 2026-12-04 · Hører til [TOOL_DESIGN.md](TOOL_DESIGN.md) §4

**Valg: `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`** (384 dim, tokenizer afkortet til 128 tokens),
`config.EMBEDDING_MODEL` / `MFKN_EMBEDDING_MODEL` og `config.EMBEDDING_MAX_LENGTH` / `MFKN_EMBEDDING_MAX_LENGTH`.
Søgning bruger **hybrid** (vektor + dansk fuldtekst, reciprocal rank fusion) som standard.

## Test

- Maskine: 4 CPU-kerner (x86-64, ingen GPU), fastembed/ONNX. En almindelig bærbar har typisk 4-8 kerner og er
  i samme størrelsesorden.
- Korpus: 119 afgørelser (19 mål + 100 tilfældige fra 2014→), ca. 2.100 chunks (nuværende chunking, ~1.500 tegn).
- 19 håndskrevne forespørgsler: omskrevne sagsbeskrivelser (ikke titler) med den kilde-afgørelse som forventet hit.
  Metrik på afgørelsesniveau (bedste chunk pr. afgørelse, cosinus).
- Fuldt korpus er 60.062 chunks. Tid = chunks / (målt chunks/s). Modeller med 512-tokens vindue er målt på 96 chunks.

| Model | Tokens | recall@5 | recall@10 | MRR | chunks/s | Estimeret fuld indeksering (60k) |
|---|---|---|---|---|---|---|
| paraphrase-multilingual-MiniLM-L12-v2 | 128 | 0,79 | 0,95 | 0,52 | 36-44 | **28 min** (målt: 27,6 min) |
| paraphrase-multilingual-MiniLM-L12-v2 | 256 | 0,74 | 0,84 | 0,48 | 14 | ca. 70 min |
| paraphrase-multilingual-mpnet-base-v2 | 128 | 0,63-0,68 | 0,84 | 0,52-0,55 | 13-16 | ca. 70 min |
| paraphrase-multilingual-mpnet-base-v2 | 512 | - | - | - | 2,8 | ca. 6 timer |
| multilingual-e5-large (query:/passage:) | 128 | 0,89 | 1,00 | 0,77 | 3,9 | ca. 4,3 timer |
| multilingual-e5-large (query:/passage:) | 512 | - | - | - | 0,8 | ca. 21 timer |
| potion-multilingual-128M (statisk, til reference) | - | 0,68 | 0,74 | 0,50 | 936 | ca. 1 min |

(Tallene for MiniLM/mpnet er fra to kørsler, hvor chunkingen blev justeret mellem kørslerne; intervallet viser
spredningen. e5-large er kun kørt på 128 tokens. Med 19 forespørgsler er ét hit ≈ 5 procentpoint.)

**Konklusion.** `multilingual-e5-large` er klart bedst, men 4 timer (128 tokens) til 21 timer (fuld længde) på CPU
er langt over budgettet på 30-40 min. Kun MiniLM@128 kan embedde hele korpus inden for budgettet, og den
placerer sig tæt på mpnet (som heller ikke kan nå det) i kvalitet. Længere vindue gav ikke bedre resultat for
MiniLM (modellen er trænet på 128 tokens).

Konsekvens: med 128 tokens ser modellen kun de første ca. 500 tegn af hvert ~1.500-tegns chunk (plus overskriften).
Det kompenseres af hybrid-søgningen, hvor fuldtekstindekset dækker hele chunk-teksten. Vil man have højere
præcision og kan leve med lang indeksering (nattekørsel), så sæt `MFKN_EMBEDDING_MODEL=intfloat/multilingual-e5-large`
og kør `mfkn-graph embed` (grafen bygges automatisk om, når modelnavnet i `Meta` afviger).

## Hybrid (fuld graf, 3.762 afgørelser, 60.062 chunks)

Samme 19 forespørgsler mod hele grafen (strengt: kun den ene kilde-afgørelse tæller, selvom mange lignende sager findes).

| Søgning | recall@5 | recall@10 | MRR |
|---|---|---|---|
| kun vektor | 0,21 | 0,21 | 0,06 |
| **hybrid (vektor + fuldtekst, RRF)** | **0,32** | **0,47** | **0,22** |
| kun vektor, kun `naevnets_vurdering` | 0,16 | 0,16 | 0,13 |
| hybrid, kun `naevnets_vurdering` | 0,26 | 0,26 | 0,15 |

Hybrid er derfor `semantic(..., hybrid=True)` som standard.

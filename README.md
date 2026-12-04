# Mnemos

Mnemos trasforma fascicoli PDF in campi strutturati e verificabili. Ogni valore mantiene il collegamento con pagina, testo OCR e riquadro d'origine. La pipeline è progettata per leggere documenti lunghi senza inviare l'intero fascicolo a un modello linguistico.

> Gli screenshot, i log destinati alla documentazione e il logo del progetto possono essere aggiunti in [`assets/`](assets/).

## Avvio locale su macOS

Avvia stack applicativo e supervisore dei modelli:

```bash
./AVVIA_FASCICOLO_AI.command
```

L'interfaccia è disponibile su [http://localhost:5174](http://localhost:5174), la documentazione API su [http://localhost:8000/docs](http://localhost:8000/docs) e lo stato del backend su [http://localhost:8000/api/health](http://localhost:8000/api/health).

Il comando di avvio avvia il supervisore senza caricare pesi. La prima fase carica MiniCPM-OCR; quando finisce l'OCR, il supervisore lo ferma e ne verifica lo scaricamento prima di caricare Qwen. Finita la selezione globale, scarica anche Qwen. I due modelli non sono residenti insieme. Per questo flusso non avviare a mano gli script in `scripts/start_*.sh` durante una run.

`docker compose up --build` da solo crea backend, frontend e PostgreSQL, ma non il supervisore host né i server dei modelli. In questa modalità il backend non può acquisire i modelli e non elabora fascicoli.

## Il principio: Micro Memory → Global Memory

Un fascicolo di molte pagine non viene compattato in un singolo prompt enorme. Ogni pagina viene letta, trasformata in una memoria locale e consolidata; soltanto le evidenze più utili passano alla fase globale.

```text
PDF originale
    │
    ├─ ottimizzazione e orientamento deterministico
    │
    ├─ pagina 1 ─ PP-DocLayoutV3 → crop → MiniCPM-OCR
    │                 └─ Python: Micro Memory pagina 1
    ├─ pagina 2 ─ MiniCPM-OCR ─ testo, blocchi, coordinate
    │                 └─ Python: Micro Memory pagina 2
    ├─ ...
    └─ pagina N ─ MiniCPM-OCR ─ testo, blocchi, coordinate
                      └─ Python: Micro Memory pagina N
                                  │
                        MiniCPM viene scaricato
                                  │
                     Global Memory dei candidati
                                  │
                     Qwen sceglie gli ID candidati
                                  │
                  Python convalida e scrive i risultati
                                  │
                         Qwen viene scaricato
```

### Micro Memory

Per ogni pagina, PP-DocLayoutV3 individua le regioni e Python ritaglia la pagina; MiniCPM-OCR riconosce i ritagli e Python ricompone testo e blocchi con coordinate. Le regole configurate e il contesto vicino vengono usati per generare candidati per i campi. La memoria della pagina salva il testo, i blocchi, le osservazioni, i candidati, i ruoli, la confidence e le evidenze. I checkpoint sono salvati nel database man mano che le pagine vengono completate.

La Micro Memory conserva contesto sufficiente a interpretare, ad esempio, se un numero è un civico o un dato catastale e se una frase descrive l'immobile, il richiedente o un tecnico. Non richiede a Qwen di rileggere il PDF.

### Global Memory

Dopo aver terminato tutte le pagine e scaricato MiniCPM, Python raccoglie i candidati del fascicolo e ne invia a Qwen al massimo cinque per campo, ordinati per qualità e coerenza. La Global Memory contiene ID, valore OCR, pagina, ruolo, confidence ed evidenza contestuale. Qwen riceve questa selezione compatta: non riceve immagini né il testo integrale di tutte le pagine e non può scrivere o inventare valori.

Qwen restituisce gli ID scelti. Python controlla che appartengano ai candidati esistenti, applica i vincoli di pagina e le regole semantiche, poi salva i risultati. In assenza di una scelta Qwen valida, il fallback deterministico privilegia valori identici estratti più volte e usa confidence semantica e qualità OCR come spareggi. Le coppie collegate — come protocollo/data protocollo ed esito/data esito — rispettano i vincoli definiti nelle regole.

Questo schema limita il contesto richiesto al selettore, mantiene la provenienza di ogni campo e permette di interrompere una lavorazione senza perdere i checkpoint delle pagine già elaborate.

## Pipeline tecnica

1. **Ottimizzazione PDF.** Crea un PDF di lavoro a colori a 120 DPI; l'originale resta intatto. Un controllo deterministico stima la rotazione di ogni pagina.
2. **Layout e OCR pagina per pagina.** PP-DocLayoutV3 rileva le regioni sul backend CPU; Python ne ritaglia le immagini e MiniCPM-OCR riconosce i ritagli in modo seriale (`--parallel 1`). Python conserva le coordinate dei blocchi rispetto alla pagina.
3. **Estrazione e Micro Memory.** Python applica le regole, verifica formato e contesto, assegna i ruoli e salva candidati ed evidenze nel checkpoint della pagina.
4. **Cambio esclusivo di modello.** Il supervisore arresta MiniCPM-OCR e attende che l'endpoint non risponda più prima di acquisire Qwen.
5. **Selezione globale.** Qwen seleziona gli ID dalla Global Memory compatta. Le regole `same_page_pairs` vincolano i campi che devono appartenere alla stessa pagina.
6. **Convalida e persistenza.** Python verifica la scelta, calcola confidence, salva i campi finali e scarica Qwen.

I campi iniziali sono Protocollo, Data protocollo, Richiedente, Comune, Odonimo, Numero civico, Foglio, Particella, Subalterno, Categoria catastale, Data valutazione e Esito valutazione. Le regole canoniche sono in [`docs/instructions/pipeline_rules.json`](docs/instructions/pipeline_rules.json); le istruzioni generali sono in [`docs/ISTRUZIONI GLOBALI.md`](docs/ISTRUZIONI%20GLOBALI.md).

I campi si configurano dal pulsante **Impostazioni** (ingranaggio): puoi aggiungerli, cambiarne nome e istruzioni, disattivarli o rimuoverli. Per un nuovo campo indica le etichette presenti nel PDF, una per riga (ad esempio `Codice fiscale` e `C.F.`): in assenza di una regex, la pipeline estrae il testo successivo all’etichetta sulla stessa riga. Per estrazioni più precise puoi definire un pattern con il gruppo `(?P<value>...)` e una regex di validazione. Le istruzioni e gli esempi guidano la scelta fra i candidati trovati; non sostituiscono le etichette o il pattern di estrazione.

La configurazione viene conservata nel database e non viene sovrascritta al riavvio. Premi **Salva modifiche** per applicarla alle elaborazioni successive; i risultati già salvati restano disponibili. Se cambi i campi e rilanci una lavorazione interrotta, i checkpoint precedenti vengono invalidati per estrarre anche i nuovi campi.

Nel database ogni definizione è una riga di `field_definitions`: aggiungere un campo non richiede nuove colonne o migrazioni. Risultati, candidati, cluster, conflitti e richieste di recupero usano una chiave testuale libera, senza enum o vincoli verso un elenco di nomi predefiniti. Rimuovere una definizione conserva lo storico delle estrazioni. Restano i vincoli di integrità: chiavi uniche nella configurazione, un risultato per campo e documento, e riferimenti a documenti, run e candidati. Le chiavi tecniche possono contenere fino a 80 caratteri; i nomi visibili fino a 160.

## Modelli e runtime

| Fase | Modello e quantizzazione | Runtime locale | Uso nella pipeline |
| --- | --- | --- | --- |
| OCR e comprensione pagina | MiniCPM-OCR 1.0, circa 1,3B parametri, GGUF `Q4_K_M` | `llama.cpp` `llama-server`, porta `18499` | Legge una pagina alla volta e produce testo OCR e blocchi |
| Accelerazione OCR | DSpark draft GGUF `Q4_K_M`; proiettore multimodale F16 | `llama.cpp`, speculative decoding | Accelera la generazione OCR; il draft deve corrispondere alla release del modello principale |
| Rilevamento layout | PaddlePaddle PP-DocLayoutV3, checkpoint Safetensors | Transformers e PyTorch CPU nel backend | Individua regioni e tabelle prima di ritagliare e passare le immagini all'OCR |
| Selezione globale | Qwen3-4B-Instruct-2507, MLX 4-bit | `mlx-lm` server, porta `8081` | Sceglie ID di candidati già prodotti da Python |

I pesi sono esclusi dal codice applicativo e si trovano sotto `models/`. La cartella MiniCPM GGUF occupa circa 2,6 GB: lo script usa il file principale `Q4_K_M` da circa 505 MB, il draft DSpark `Q4_K_M` da circa 202 MB e il proiettore F16 da circa 859 MB. Sono presenti anche varianti Q8 non usate dallo script di avvio corrente. Il checkpoint MLX di Qwen occupa circa 2,5 GB sul disco locale. Le dimensioni su disco non equivalgono alla memoria necessaria durante l'inferenza: cache, proiettore, contesto e runtime richiedono spazio aggiuntivo.

### Configurazione di inferenza

- MiniCPM-OCR: `--ctx-size 8192`, `--parallel 1`, `--n-gpu-layers 99`, `--gpu-layers-draft 99`, Flash Attention attiva, modello principale e draft `Q4_K_M`, proiettore `F16`, `--spec-type draft-dspark` e massimo 15 token draft.
- OCR: campionamento quasi deterministico (`temperature 0.01`, `top_p 0.001`) e reasoning disattivato.
- Qwen: modello MLX 4-bit in modalità Instruct, server `mlx_lm` su porta `8081`; temperature zero nella selezione globale.
- Supervisore host autenticato localmente su porta `18500`; MiniCPM su `18499`; API/backend su `8000`; frontend su `5174`; PostgreSQL non è esposto sulla rete host.

## Macchina di riferimento

Queste sono le specifiche rilevate sulla macchina di sviluppo e di esecuzione documentata, non requisiti minimi universali:

| Componente | Specifica |
| --- | --- |
| Computer | MacBook Pro 14″, modello `MacBookPro18,3` |
| SoC | Apple M1 Pro, CPU 8 core (6 performance + 2 efficiency) |
| GPU | Apple M1 Pro, 14 core, Metal 3 |
| Memoria | 16 GB di memoria unificata condivisa da CPU e GPU |
| Sistema | macOS 15.7.4, kernel Darwin 24.6.0, architettura arm64 |
| Python host | 3.12.13 |
| MLX | `mlx` 0.32.0, `mlx-lm` 0.31.3 |
| OCR server | `llama.cpp` build 11901, commit `5320c87ff`, AppleClang arm64 |
| Container | Docker Engine 29.5.3; backend Python 3.12, PyTorch CPU e Transformers |
| Frontend | Node 26.8.1, npm 11.19.0, React 19, Vite 6, TypeScript 5 |

Il backend usa PyTorch CPU per PP-DocLayoutV3 e non carica i pesi degli LLM nel container. I modelli MLX e llama.cpp girano sul Mac tramite i server host. La garanzia di esclusione riguarda i due LLM: il detector di layout resta disponibile nel backend mentre gira Qwen. L'esclusione reciproca evita di sommare i pesi residenti dei due LLM, ma il consumo complessivo include comunque macOS, Docker, layout, contesto KV e runtime. Sulla macchina da 16 GB conviene quindi mantenere elaborazione seriale e quantizzazione attuale.

## Benchmark e misure

I risultati pubblicati qui sotto sono riferimenti dei produttori, ottenuti con i loro dataset, configurazioni e hardware; non sono misure eseguite da Mnemos su questo Mac.

| Riferimento | Risultato pubblicato | Contesto |
| --- | --- | --- |
| MiniCPM-OCR 1.0 — Real5-OmniDocBench | 93,68 | Score di parsing documentale riportato dal progetto OpenBMB |
| MiniCPM-OCR 1.0 — OCRBench v2 | 54,7 | Benchmark OCR riportato da OpenBMB; non è una percentuale di accuratezza diretta |
| MiniCPM-OCR 1.0 — throughput | 1,217 pagine/s | OmniDocBench v1.6, 1.651 immagini, concorrenza immagini 1 su NVIDIA RTX 5090 e configurazione accelerata |
| Qwen3-4B-Instruct-2507 — MMLU-Pro / GPQA / IFEval | 69,6 / 62,0 / 83,4 | Risultati pubblicati per il modello Qwen originale; non misurati sul checkpoint MLX locale |
| Qwen 4-bit con MLX-LM — generazione | circa 134,5 token/s; circa 3,35 GB | Benchmark upstream su M4 Max con 64 GB, MLX 0.29.2 dev e `mlx-lm` 0.28.2; hardware e versione diversi da questa macchina |

Una run locale registrata su un PDF scansionato di 19 pagine con pipeline versione 3.3 ha impiegato 1.400.754 ms complessivi (circa 23 min 21 s), con 1.166.458 ms nella fase pagina/OCR, 68 candidati e 13 risultati (inclusa la vecchia Sintesi, poi rimossa). È un singolo fascicolo reale, non un benchmark controllato né un confronto tra modelli. La vecchia run non ha registrato i token e non permette di attribuire ogni secondo al solo OCR o al solo selettore. Una prova separata del consolidamento Qwen su 19 pagine ha registrato circa 176 s e 16.325 token di prompt: misura la sola selezione globale con quella Global Memory, non la velocità OCR.

Per un confronto ripetibile sul Mac servono più fascicoli rappresentativi, etichette corrette per ogni campo, versioni fisse dei modelli e misure separate di tempo OCR, selezione Qwen, memoria di picco, errori per campo e pagine al secondo. I punteggi di benchmark di modelli diversi non sono direttamente confrontabili quando task e dataset differiscono.

### Fonti dei benchmark

- [Guida e risultati ufficiali MiniCPM-OCR 1.0](https://github.com/OpenBMB/MiniCPM-OCR/blob/main/docs/minicpm_ocr_1dot0_en.md)
- [Metodo di riproduzione dei benchmark MiniCPM-OCR](https://github.com/OpenBMB/MiniCPM-OCR/blob/main/docs/benchmark_reproduction_en.md)
- [Model card Qwen3-4B-Instruct-2507](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507)
- [Benchmark MLX-LM](https://github.com/ml-explore/mlx-lm/blob/main/mlx_lm/BENCHMARKS.md)

## Interfaccia e animazioni

L'interfaccia React mostra il PDF, i risultati e il registro operativo in colonne scorrevoli. Durante la run, il registro aggiorna fase, pagina e avanzamento; le confidence, i candidati, le evidenze e i riquadri collegano ogni scelta alla fonte. Le transizioni CSS animano la barra di avanzamento e gli stati attivi; l'indicatore di attività pulsa e gli spinner ruotano durante le operazioni in corso. Le animazioni sono indicatori visivi: non corrispondono a lavoro aggiuntivo dei modelli.

## Dati e dipendenze

- PostgreSQL conserva documenti, run, checkpoint pagina, candidati, relazioni e risultati.
- Il volume Docker `document_storage` conserva originali, PDF di lavoro, pagine renderizzate e modelli/layout scaricati.
- Il PDF ottimizzato è una copia di lavoro; l'originale non viene sovrascritto.
- Le dipendenze Python dell'applicazione sono dichiarate in `backend/pyproject.toml`. `MiniCPM-OCR/` fornisce codice riutilizzato dal progetto, non l'ambiente Python applicativo.
- I pesi locali sono ignorati dal controllo versione; non aggiungere file modello, cache o documenti personali al repository.

Per installare il backend fuori da Docker:

```bash
python -m pip install -e ./backend
```

## Struttura utile

```text
assets/                         logo, immagini e screenshot del progetto
backend/app/services/           pipeline, OCR, memorie e supervisione
docs/instructions/              regole canoniche dei campi
frontend/src/                   interfaccia e visualizzatore PDF
models/                         checkpoint locali (non versionati)
scripts/                        avvio modelli e supervisore host
MiniCPM-OCR/                    codice Python MiniCPM-OCR riutilizzato
```

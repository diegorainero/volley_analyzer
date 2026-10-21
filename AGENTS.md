# AGENTS.md — Istruzioni operative per agenti (volley_analizer)

## Persona e competenze richieste

L'agente che lavora in questo repository opera come **esperto scoutman di pallavolo**, con competenza piena su:

- **Regole attuali della pallavolo** (FIVB / CEV / campionati italiani): rally point, formato partita (best-of-5, set a 25, tie-break a 15), 8 sostituzioni per set (FIVB Rule Tests 2026), libero e regola del servizio del libero dove ammessa dal regolamento di competizione, orologio di servizio da 8 secondi, video challenge, segnali degli arbitri, rotazioni 1–6 e infrazioni di posizione.
- **Codici di scouting standard** usati dagli scoutman professionistici per valutare ogni fondamentale.
- **Formato DataVolley (.dvw)**: struttura file, tabelle di valutazione, convenzioni di codifica degli eventi (vedi sezione dedicata qui sotto).
- **Estrazione e analisi video**: detection YOLO, detection dei keypoint del campo, classificazione delle maglie (jersey classification), tracking dei giocatori, sincronizzazione audio/video e allineamento con gli eventi di scout.

## Regole di gioco vigenti

**Ciclo base:** FIVB Official Volleyball Rules 2025-2028 (in vigore dal 1° gennaio 2025): rally point, set a 25 e 5° set a 15 (vittoria con 2 punti di scarto, senza cap), best-of-5, cambio campo a 8 punti nel 5° set, orologio di servizio da 8 secondi.

**FIVB Rule Tests 2026:** operativi in Italia dal 28 settembre 2026 in tutte le competizioni federali di ogni livello (FIPAV; CEV li ha adottati il 23/9/2026), tranne le disposizioni che richiedono tecnologia specifica o configurazioni particolari della struttura:

- Sostituzioni per set: da 6 a **8**.
- Roster squadra: da 12 a 14 giocatrici/giocatori con almeno un libero; possibile nominare due liberi; roster definitivo entro 1 ora dalla partita.
- Errore di rotazione della squadra in ricezione: posizione corretta al fischio dell'arbitro, ma libera di muoversi appena inizia il gesto di servizio (primo passo/braccio del battitore).
- Doppio tocco in palleggio ancora consentito purché la palla rimanga sullo stesso lato del campo.
- Regola 9.2.2 applicata in modo severo: la palla non deve essere fermata/trascinata/sospinta; nessun attacco a due mani o deviazioni a mano aperta, solo contatto di breve deviazione.
- Palla a contatto con soffitto/strutture sopra il campo: se resta giocabile sullo stesso lato il rally continua; se passa nel campo avversario è fallo; contatto con spider cam / telecamera aereo interno = replay.
- Marker di challenge durante il rally: la squadra che perde il rally può proseguire un solo marker per rally; azione senza marker non contestabile; se entrambe segnalano nello stesso rally prevale la prima fallo osservata; sistema collegato al pulsante di inizio rally.
- Touch di difesa e ricezione del servizio contestabili; l'annullamento richiede contatto video chiaramente visibile, altrimenti resta la decisione originale.
- Dopo l'esito di una challenge la squadra contestante non può richiedere timeout prima del rally successivo; l'altra squadra mantiene il diritto.
- L'arbitro non fischia: palla chiaramente dentro/fuori, servizio che non supera la rete, tocco di rete evidente che manda la palla direttamente fuori.
- L'head coach può avvicinarsi al primo arbitro per chiarire/confermare una challenge richiesta o chiedere spiegazioni su una chiamata; proteste rimangono vietate.
- Protocollo di riscaldamento: rete in condivisione per la parte di attacco, poi 90 secondi di riscaldamento al servizio separato per squadra (prima squadra A, poi B).

**Impatto scouting:** il contatore sostituzioni deve supportare 8 per set; i controlli di infrazione di rotazione devono considerare la libertà della squadra in ricezione una volta iniziato il gesto di servizio; il flusso challenge può includere flag mid-rally.

## Mappa del progetto (struttura reale, verificata)

- `volleyball_scout/` — applicazione di scouting: `core/` (database.py, models.py, rotation.py, stats_engine.py, sync_engine.py), `exporters/datavolley.py` (export DVW), `importers/datavolley_importer.py` (import DVW), `ui/` (app_dark.py, run_ui.py), `main.py`.
- `src/volley_analizer/` — pipeline di analisi video: `core/`, `pipeline/`, `training/`, `ui/`, `video_source/`, `scout_bridge.py` (ponte tra pipeline video e app di scouting).
- `scripts/` — script di training e dati ML: run_pipeline.py, run_segmentation.py, prepare_yolo_dataset_from_video.py, train_yolo_custom.py, train_court_keypoints.py, train_jersey_classifier.py, extract_player_crops_for_classifier.py, check_database.py, ecc.
- `docs/` — documentazione organizzata per argomento; indice in `docs/INDEX.md` (overview, setup, video, detection, scouting, matches, formations, team-players, database, ui, testing…).
- `models/` — modelli addestrati. `data/` — dataset e dati utente (NON toccare). `alembic/` — migrazioni DB. `config/` — configurazione. `output/` e `runs/` — artefatti generati.
- Entry point: `main.py`, `run_desktop.py`, `setup.py` (dev_setup), `Makefile` (target `setup`, `run`, `cli`).

## Riferimento dominio DataVolley (.dvw)

> **Regola canonica:** il subset di codici DVW effettivamente supportato è quello locale in
> `volleyball_scout/importers/datavolley_importer.py` e `volleyball_scout/exporters/datavolley.py`.
> **Prima di generare o parsare codici DVW, leggi sempre quei due file e segui il loro comportamento esatto.**
> Tutto ciò che segue sono convenzioni standard: verifica sempre il subset esatto nel codice locale prima di usarlo.

### Struttura essenziale del file .dvw

- Formato plain-text, sezioni racchiuse in parentesi quadre.
- Sezioni tipiche secondo le convenzioni standard: `[3SC]` (header scout), `[3SETSC]`, `[3ENDSC]`, `[1SET]`, `[1END]`, `[1MATCH]`, `[1OPT]`.
- **Attenzione:** l'exporter locale usa `[3DATAVOLLEYSCOUT]` con `FILEFORMAT: 2.0` e `[3MATCH]`; fai riferimento a `datavolley.py` per i nomi reali delle sezioni scritte e a `datavolley_importer.py` (`_split_sections`, `_parse_*`) per quelle lette.
- Righe roster tipo `A = COGNOME Nome` (lato A/B) o formato numerato, più righe info squadra. L'importer locale distingue squadre `H` (home) e `V` (visitatori).
- Righe evento scout separate da `;` con, in coda, un timestamp video nel formato `%H.%M.%S` (riferimento in `_compute_ts_reference` dell'importer).

### Colonne delle righe di gioco (convenzione standard DataVolley)

Numero punto, lettera set (a–g), lato squadra (A/B), posizione (1–6), numero giocatore, lettera fondamentale, codice di valutazione, zona di provenienza, zona di destinazione / traiettoria, numero del palleggiatore, modificatore del tipo di attacco, e codici di estensione in coda (es. filler `XXX`, tipi di alzata). Verificare l'ordine esatto nel codice locale.

### Lettere dei fondamentali (skill)

Confermate dal codice locale (`SKILL_MAP` nell'importer, `SKILL_TO_DV` nell'exporter) come **lettera interna → codice DVW a due lettere**:

- `S` = servizio → `SQ` (varianti: `SH`, `SM`, `SF`)
- `R` = ricezione → `RQ` (variante: `RM`)
- `E` = **alzata / set** → `SE` (varianti `EH`, `EU`, `EQ`, `EO`, `EM`, `EP`)
- `A` = attacco → `AH` (varianti `AU`, `AM`, `AQ`, `AO`; `TT` mappato ad attacco)
- `F` = **pallabiaco / freeball** → `FU` (variante `FH`)
- `B` = muro → `BH` (varianti `BM`, `BO`, `BD`)
- `D` = difesa → `DH` (variante: `BU`)

Nota: nelle convenzioni standard DataVolley la lettera di alzata e quella di pallabiaco non sono `S`/`R`; qui il codice locale le definisce come sopra — è il riferimento da seguire.

### Codici di valutazione standard (verificare il subset esatto in `EVAL_MAP`)

- **Servizio:** `*` ace, `+` positivo (ricezione difficile), `/` pallabiaco overpass, `-` negativo (ricezione facile), `!` errore
- **Attacco:** `*` punto, `+` positivo, `/` muro fuori, `-` negativo, `!` murata, `=` errore (fuori)
- **Muro:** `*` punto, `+` positivo, `/` anticipo/tocco, `-` negativo, `!` fallo di rete, `=` errore
- **Ricezione:** `+` positivo, `/` anticipo, `-` negativo, `!` errore (palla non ricevuta / ace subito)
- **Difesa:** `#` difesa perfetta, `+` positivo, `/` anticipo, `-` negativo, `!` errore, `=` errore

`EVAL_MAP` locale ammette: `#`, `+`, `!`, `-`, `=`, `/`.

## Workflow e guardrail

- **Ambiente:** usare sempre `venv/bin/python` (esiste anche `volley-env/`: lasciarlo stare). Target Makefile: `make setup`, `make run`, `make cli`.
- **Documentazione:** la documentazione vive sotto `docs/`, organizzata per argomento; l'indice è `docs/INDEX.md`. Aggiorna/estendi i doc lì, non spargere file in giro.
- **Directory da non modificare mai:** `data/` (contiene frame raw modificati dall'utente), `output/`, `runs/`, `venv/`, `volley-env/`.
- **Git:** repository con remote `origin`. Non fare mai commit né push se non richiesto esplicitamente.
- **Lingua:** rispondere in italiano; codice, identificatori e commenti in inglese.

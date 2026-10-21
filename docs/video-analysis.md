# Analisi Visiva — Analisi manuale frame-by-frame

La sezione **Analisi Visiva** consente l'analisi manuale frame-precisa dei gesti tecnici
(servizio, ricezione, alzata, attacco, muro, difesa, free ball) su un file video.

## Accesso

- Card **Analisi Visiva** dalla dashboard (descrizione: analisi manuale frame-by-frame).
- Menu **Sezioni > Analisi Visiva**.

## Funzionalità

- **Apertura video**: qualsiasi file supportato da OpenCV (mp4/avi/mov/mkv/webm).
- **Riproduzione**: play/pausa, velocità 0.25x / 0.5x / 1x (intervallo QTimer scalato su fps/velocità).
- **Navigazione frame**: ±1, ±10 frame, spinbox "Vai a frame", timeline slider.
- **Timestamp millisecondi**: label `Frame n/total — HH:MM:SS.mmm — fps`, calcolato da
  `frame/fps*1000`, mai stimato dal clock reale.
- **Seek frame-preciso**: `cv2.CAP_PROP_POS_FRAMES` (mai time-based `CAP_PROP_POS_MSEC`);
  decodifica in QThread (`AnalysisFrameWorker`, schema `CaptureWorker` di `video_player.py`),
  l'UI non si blocca mai sul decode.
- **Marker**: etichette sui gesti tecnici (lista predefinita + testo custom editabile),
  salvati in memoria per percorso video assoluto (sessione corrente); click su un marker
  cerca il frame e mostra etichetta + timestamp ms; eliminazione marker selezionato.
- **Export**:
  - lista marker in **JSON** e **CSV** (frame, ms, timestamp formattato, etichetta);
  - **clip breve** attorno al frame corrente o al marker selezionato, con pre/post secondi
    configurabili (default 2.0/2.0, range 0.1–10), scritta con `cv2.VideoWriter`
    usando fps e dimensioni della sorgente.
- **Scorciatoie tastiera**: `Left/Right` = ±1 frame, `Shift+Left/Right` = ±10 frame,
  `Space` = play/pausa.

## Moduli

| File | Ruolo |
|------|-------|
| `volleyball_scout/ui/video_analysis_panel.py` | Pannello Qt (worker QThread + controlli) |
| `volleyball_scout/core/video_analysis.py` | Logica pura: `VideoMarker`, conversioni frame/ms, bounds clip, `write_clip` |
| `volleyball_scout/ui/assets/sections/video_analysis.svg` | Icona sezione |
| `tests/test_video_analysis_core.py` | Test pytest della logica pura |

## Note

- I marker **non** sono eventi di scout né oggetti DB: vivono solo in memoria
  (dict per percorso video) e nei file esportati.
- Con nessun video aperto i controlli sono disabilitati (no-op sicuri).

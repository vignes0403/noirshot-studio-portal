# Branch: Phase 1 — Studio Switching Infra
- **Status:** COMPLETED
- **Owner Agent:** `opencode` (backup: `agy`)
- **Last Updated:** 2026-12-13

## 1. Entry Points & Paths
- **Master Switcher Script:** `/home/vigneswaran-m/.local/bin/studio`
- **Desktop / Menu Launchers:** CLI-first (`studio image|voice|3d|llm|free|status|new`)
- **Project Output Root:** `/mnt/ai_data/outputs/projects/YYYY-MM-DD_<slug>` (`latest` symlink)
- **Models / Ports Used:** SD.Next (`:7860`), Voice Studio (`:7861`), AssetFurnace (`:8777`), Ollama (`:11434`), Open WebUI (`:8080`)

## 2. Current State & Active Steps
- [x] Verify Voice Studio port (`:7861`) & AssetFurnace (`:8777`) clean stop behavior (patched Indic-Speak `PreTrainedTokenizerFast` fallback in `inference.py` and `viewer/serve.py` stop pattern)
- [x] Lock in non-root VRAM handoff & `Shared1` mount pre-flight check
- [x] Fine-tune daily switching & dated project folder creation (`studio new <slug>`)
- [x] Dry-run Image → Voice → 3D → Free GPU and confirm VRAM clears (~0.54 GiB idle)

## 3. Blockers / Constraints
- Strictly non-root (`sudo` forbidden in switching scripts).
- 16 GB VRAM ceiling on RX 9060 XT: one heavy GPU app active at a time.

## 4. Verification Proof (Fill Before Promoting to Completed)
- **Command / Check:** `studio voice && studio status && studio free` + `studio free && studio image && studio status && studio free` + `studio new test-handoff`
- **Observed Result:** All ports (`:7861`, `:8777`, `:7860`) bound and stopped cleanly without `sudo`; VRAM returned to `577,687,552 B` (~0.54 GiB) idle; `/mnt/ai_data/outputs/projects/latest` linked to `2026-12-13_test-handoff`.

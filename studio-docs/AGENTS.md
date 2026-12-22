# NOIRSHOT Studio — Core Agent & Documentation Contract

## 1. Resume-First Protocol (No Full Reloads)
- **Docs Root:** `/home/vigneswaran-m/agent-workspace/studio-docs`
- On session start, read ONLY `RESUME.md` and run `git -C /home/vigneswaran-m/agent-workspace/studio-docs log -n 3 --oneline` to see the last verified change and continue immediately.
- Read `STUDIO_STATE.md` or a specific `branches/<slug>.md` **only on demand** when you need an exact path, port, model, or step detail.

## 2. Silent Auto-Update Rules (Option B: Index + Branches)
- Whenever a path, port, model, infra script, or milestone changes, update directly without asking:
  1. **Always update `RESUME.md`** in place (Last Update, Active Branch, Immediate Next Step — strictly <= 10 lines).
  2. **Update `STUDIO_STATE.md` in place** (overwrite stale entries; cap ~120 lines; never append chat logs—Git stores history) and/or the active `branches/<slug>.md`.
  3. **New branch:** Copy `branches/_TEMPLATE.md` to `branches/<slug>.md` and link it in `STUDIO_STATE.md` Quick Navigation Index + Section 3.
  4. **Completed task:** Strip troubleshooting noise from the branch sheet and promote one verified line to `STUDIO_STATE.md` Section 4.

## 3. Workstation Guardrails
- **Evidence only:** Never invent paths, ports, flags, or models; mark unconfirmed items `UNVERIFIED`.
- **Hardware safety:** Never place Python venvs on NTFS (`Shared1`), never dump large caches on `/`, respect 16 GB VRAM exclusivity on RX 9060 XT, and never run `sudo`.

## 4. Audit Receipt (Required)
- End every completed task with one line:
  `DOC_AUDIT: updated <exact file path(s)> | change: <short 1-line summary>`

# Abschlussbericht — Autonomes Multi-Agenten-Orchestrierungssystem mit globalem Model Lock

Datum: 2026-12-30  
Projekt: `/home/dominik/orchestor`  
Klassifikation: **VERIFIZIERT MIT EINSCHRÄNKUNGEN — ACCEPTED WITH LIMITATIONS** (Phase C PASS; Phase F Architektur/Security/Acceptance PASS)  
Basis-System: unabhängige Architektur- und User-Acceptance-Reviews PASS (`audit/06`, `audit/09`).

## 1. Gesamtklassifikation und Statuskategorien

Das Basis-Orchestrierungssystem (29 OpenCode-V2-Agenten, deterministischer Zustandsautomat, Review-/
Qualitätsgates, Recovery, Berechtigungen, geskripteter Lebenszyklus, reale OpenCode-Läufe) ist
implementiert und verifiziert. Der geforderte **mandatory globale Model Lock** ist implementiert und
durch 97 automatisierte Tests, Smoke-Lifecycle, echten isolierten OpenCode-Plugin-Lauf und statische
Governance-Prüfungen verifiziert. Die Phase-C-Design-Reviews (Architektur, Sicherheit, Machbarkeit,
Testing) waren nach Überarbeitung PASS (`audit/12`). Die Phase-F-Reviews der Umsetzung haben in
Runde 1 Findings geliefert; alle Block/High/Mid-Findings wurden adressiert (`audit/15`) und die
finalen Re-Reviews sind PASS: Architektur (`audit/16`), Security (`audit/17`), User-Acceptance
(`audit/18`) — **ACCEPTED WITH LIMITATIONS**.

Statuskategorien:

- **Implementiert und verifiziert:** Zustandsautomat, Rollen-/Qualitätsgates, alle 29 Agenten ohne
  `model:`-Pin, Session-API-basierter Projekt-Model-Lock, SHA-256-gepinntes lokales Plugin,
  Konfigurations-/Delegations-/Runtime-Verifikation, fail-closed Mismatch-Gates, strukturierte
  menschliche Migration, Recovery/Status/Validate/Audit, 97 Tests, Smoke, realer Runtime-Check.
- **Implementiert, nicht vollständig verifiziert:** vollständige modellgetriebene Multi-Wellen-Läufe
  auf beliebigen Anwendungen; `compaction`/`generate`-Hook-Routing (registriert, in V2.7 nicht
  unabhängig ausgelöst); Provider-Ausfall-Retry-Verhalten (strukturell geprüft, nicht gegen einen
  fehlschlagenden Provider simuliert); Worktree-Modus (bewusst deaktiviert).
- **Geplant, nicht implementiert:** Worktree-Wrapper, parallele Wellen, Plugin-/Kernel-Schreib-
  Interception, automatische Out-of-Scope-Reconciliation.
- **Vom Umfeld nicht unterstützt:** Kernel-/UID-Sandbox für Subagenten; Provider-seitige
  Modell-Attestierung; externe Identitätsprüfung menschlicher Freigaben.

## 2. Architektur

- **OpenCode-native Definitionen:** `.opencode/agents/` (29 Agenten, alle ohne `model:`-Feld),
  `.opencode/commands/` (`/autonomous`, `/autonomous-status`),
  `.opencode/skills/autonomous-orchestration/` (`SKILL.md` + 4 Referenzen), `opencode.json`
  (`subagent_depth: 2`).
- **Model-Lock-Plugin:** `.opencode/plugins/model-lock.ts` (nur OpenCode-SDK + Node-Built-ins,
  menschlich gepflegt, `.opencode/**` für Agenten edit-deny, SHA-256 im Lock gepinnt) mit
  `experimental.model.resolve`: `title` wird auf das Lock-Modell gezwungen; `primary`/`compaction`/
  `generate` mit abweichendem Modell werfen `MODEL_LOCK_VIOLATION` vor Output/Tool-Arbeit und
  schreiben eine `MV-*`-Violation; unbekannte Kinds und fehlende/mehrdeutige Locks schlagen fail-closed
  fehl; Session-zu-Projekt-Zuordnung über Parent-Chain/aufgezeichnete Sessions; bei mehreren
  Projekten mit unterschiedlichen Locks werden ungebundene Sessions strikt mit
  `MODEL_LOCK_AMBIGUOUS` blockiert und müssen menschlich per `session-bind` gebunden werden.
- **Zustandsmaschine:** `orchestration/orchctl.py` (Python-Stdlib) mit atomaren Schreibvorgängen
  unter `flock`, kanonischem `state.json`, vollständig gerenderten Ansichten, Drift-Erkennung und
  Model-Lock-Integritätsprüfungen.
- **Konfiguration/Katalog:** `orchestration/config.json` enthält Limits, `model_policy`
  (`project_lock`, `local_plugin`, `any_fallback=false`) und Review-Dimensionen; **keine**
  Rollen-Modell-Map. `orchestration/agent-catalog.json` enthält 29 Agenten mit Fähigkeiten,
  Dimensionen und Delegationen; **keine** `model_role`-/Modellfelder.
- **Persistenz:** `.autonomous/projects/<id>/` mit IDEA, REQUIREMENTS, ASSUMPTIONS, ARCHITECTURE,
  PLAN, WAVES, DAG, TASKS, REVIEWS, QUALITY, RESULTS, BASELINES, FAILURES, ADRs, STATE, RECOVERY,
  FINAL_ACCEPTANCE; kanonischer `project.model_lock` mit Quelle, Kontext, Plugin-SHA, Token-Hash,
  Delegationschecks, Runtime-Observations, Violations und Migrationshistorie.

## 3. Agenten und Model Lock

- **Primary:** `autonomous-orchestrator` (Lebenszyklus, Freigaben, Wellen, Gates, finale Abnahme;
  keine Produktions-Edits, kein `opencode run`, kein Code-Mode).
- **Discovery/Planung/Reviews/Implementierung:** `idea-discovery`, `implementation-planner`,
  `alternative-planner`, 8 Plan-Reviewer, 11 Spezialisten, Ausführungs-Reviewer (Code/Testing/
  Security/Performance/UX), `acceptance-reviewer`.
- **Einheitliches Modell:** `orchctl init` benötigt eine aktive OpenCode-Session
  (`OPENCODE_SESSION_ID` + `opencode api GET /api/session/<id>`) und speichert exakt
  `provider/model#variant` (auch verschachtelte Slashes wie `nvidia/minimaxai/minimax-m3.1-flash`)
  als unveränderlichen Projekt-Lock. Es gibt keinen Config-/Rollen-/Env-/Default-Fallback;
  Initialisierung außerhalb einer OpenCode-Session schlägt fail-closed fehl. Alle 29 Agenten und
  alle verschachtelten Delegationen erben den Lock.
- **Kapazitätsbasierte Auswahl:** Agentenprofil/Aufgabe bleiben Spezialisierungs-Sache; Modellwahl
  ist vollständig von der Rolle entkoppelt. `task-assign --model` und Rollen-Modelle wurden entfernt.

## 4. Verifikationsstufen und Fail-Closed-Verhalten

- **Level 1 — Konfiguration (`validate`/Gates/Status):** Lock vorhanden/konsistent/kanonisch,
  Version = 1 + Migrationen, Historien-/ADR-/Approval-Kette, exakt 29 Katalog-Agenten und
  Dateiparität, keine `model_role`/Modellfelder in Config/Katalog, keine `model:`-Pins (auch nicht
  quoted/JSON-style), keine Symlinks, Plugin-SHA und Token-Hash gepinnt, `opencode.json` konsistent.
- **Level 2 — Delegation:** `task-assign` verifiziert die Eltern-Session per Session-API
  (API-Fehler blockiert), prüft Agentenkonfiguration, stempelt Lock-Modell und
  `model_lock_version`; `task-session` verifiziert die Kind-Session (API-Fehler blockiert, außer
  passende Plugin-Observation existiert), `review-add --session-id` ist verpflichtend und prüft
  Reviewer-Sessions fail-closed. Diese Checks bleiben `CONFIGURATION_VERIFIED`.
- **Level 3 — Runtime:** Das Plugin schreibt für jede primäre Kompilation/Generierung/Runtime
  eine `MO-*`-Observation über den authentifizierten Plugin-Kanal (`runtime-token`, 0600) in den
  kanonischen Zustand; Mismatches werden als offene `MV-*`-Violation blockiert. `task-result`
  verlangt für Tasks mit `session_id` eine passende primäre Runtime-Observation (`VERIFIED`);
  Session-lose Skript-Harness-Tasks bleiben ausdrücklich `CONFIGURATION_VERIFIED`. Gates prüfen
  zusätzlich das aktuelle Session-Modell per API. `VERIFIED` bedeutet Dispatch-/Runtime-Metadaten-
  Ebene, nicht Provider-seitige Attestierung.
- **Fail-Closed:** Keine offene Violation, kein Mismatch, kein Config-/Plugin-/Sessionfehler wird
  still akzeptiert; Tasks, Waves und finale Abnahme werden blockiert. Keine Fallback-/Wechsel-Logik.
  `status`/`validate`/`recover` zeigen Lock, konsistente Agenten, Delegationschecks,
  Runtime-Coverage, Mismatches und Remediationspfade.

## 5. Immutable Lock, Migration, Recovery

- Der Lock ist nach `init` unveränderlich; kein Agent/Befehl kann ihn im Normalbetrieb ändern.
- Änderungen nur über strukturierte menschliche Freigabe:
  `approval-request --action model_migration --new-model <canonical>`, menschliches
  `approval-grant`, menschliches `model-migrate`; Freigaben sind einmalig konsumierbar, Details-
  Freitext ist nicht autoritativ, laufende/accepted Projekte sind blockiert. Migration erzeugt ADR,
  Migrationshistorie, supersediert offene Violations und setzt Runtime-Coverage auf die neue
  Lock-Version zurück; alte Evidenz bleibt erhalten.
- Menschliche Befehle (`approval-grant/deny`, `model-migrate`, `model-violation-resolve`) werden
  bei gesetztem `OPENCODE_SESSION_ID` oder fehlendem TTY abgelehnt; `model-runtime-record` benötigt
  Plugin-Marker und Projekt-Token. Agenten haben zusätzlich explizite Shell-/Edit-Denies.
- Lock, Historie und Verifikation überleben Restart, Recovery, Block/Unblock, Render und
  Kontextkompaktierung (Dateizustand); `recover` unterscheidet fehlende Observation, Violation und
  Provider-Unavailability.

## 6. Sicherheitsmodell und Restrisiken

- Explizite Deny-All-Regel für alle 29 Agenten; MCP/Web/Code-Mode/`question`/externe Verzeichnisse
  gesperrt; Umgebungs-/Secret-Pfade (inkl. SSH-Keys, netrc/npmrc, secrets.yaml, credentials.json,
  p8/jks, Runtime-Token) gelesen/bearbeitet deny; Runtime-Token zusätzlich read/edit-deny.
- Orchestrator: kein Edit, kein `opencode run`/Git-Shell/Worktree; Shell nur enge Allowlist;
  zusätzliche Denials für Approval-Grant/Deny, `model-migrate`, `model-runtime-record`,
  `model-violation-resolve`, `--model`, `--declared-model`, Session-/Env-Injection.
- Reviewer-/Planner-Schreibrechte auf eigene Dateinamen begrenzt; Plugin und Kontrollebene sind
  für Agenten nicht editierbar; Observationen/Events werden gegen Historie und Schema geprüft;
  Baseline-/State-Tamper-Erkennung bleibt aktiv.
- **Dokumentierte Restrisiken:** keine Kernel-/UID-Sandbox (gleicher OS-Benutzer; erlaubte
  Test-/Build-Kommandos können theoretisch lokale Dateien lesen/ändern oder TTY/Env simulieren —
  `RISK-001`, `RISK-017`); Provider-seitige Modellsubstitution nicht beobachtbar; experimentelle
  `experimental.model.resolve`-API; `compaction`/`generate` nicht unabhängig ausgelöst; selbst-
  berichtete Testevidenz wird durch unabhängigen `testing-reviewer` geprüft; selbst-assertierte
  menschliche Identität (`--granted-by`); Session-IDs im kanonischen `.autonomous/**` dürfen nicht
  geteilt/committet werden (Markdown redigiert sie).

## 7. Tests und reale Nachweise

- **Automatisierte Suite:** **97 Tests**, Exit 0, `OK` (`Ran 97 tests in 228.951s`):
  76 Zustandsmaschinen-/Integrationstests inkl. 31 `ModelLockTests`, 16 Definition-/Berechtigungs-
  tests, 5 Unit-/Redaktions-Tests. Abgedeckt: Session-API-Init (inkl. Slash-Modelle), Lock-Immutabilität/Tamper,
  alle 29 Agenten, quoted/echte Frontmatter-Pins, Rollen-Config-Ablehnung, exakte Inventarprüfung,
  Delegations-/Child-/Reviewer-/Runtime-Mismatch-Blocks, Session-API-Fehler fail-closed, fehlende
  Observation, Config-vs-Runtime-Taxonomie, kein Fallback, Recovery/Resume, genehmigte Migration/
  Replay-Schutz/accepted-Block, Approval-/Plugin-Hash-/Token-Drift, forged Observations, Redaktion,
  menschliche CLI-Guards, Coverage-Edge-Fälle.
- **Skript-Lebenszyklus:** `stage=ACCEPTED`, Lock `opencode-go/deepseek-v4.1-flash#default`,
  `model_consistency=CONFIGURATION_VERIFIED`, Validierung 0 Fehler/0 Warnungen.
- **OpenCode:** `debug config`/`debug agents` Exit 0; 50 Agenten geladen, 29/29 Katalog-Agenten,
  Custom-Agenten `model=null` (erben Lock).
- **Realer isolierter Runtime-Check** (`artifacts`: `audit/verification/model-lock-runtime-check.json`,
  Sitzungs-IDs redigiert): Session-API-Lock; passender Primary erlaubt und `VERIFIED` beobachtet;
  Mismatch-Primary mit `MODEL_LOCK_VIOLATION` blockiert und `MV-001`/`MISMATCH`; verschachteltes
  Kind ohne Pin erbt Lock und wird beobachtet; absichtlich falsch gepinntes Kind blockiert; Multi-
  ungebundene Multi-Projekt-Session mit unterschiedlichen Locks wird fail-closed mit
  `MODEL_LOCK_AMBIGUOUS` blockiert (keine Observations geschrieben); explizites menschliches
  `session-bind` bindet Sessions;
  fehlendes `projects`-Verzeichnis mit `ACTIVE_PROJECT` fail-closed; Root-Auflösung über
  `ctx.location.directory` bei abweichendem Server-cwd.
- **Governance:** Strict-Verifier und Konsistenzprüfung werden nach Abschluss der Phase-F-Re-
  Reviews frisch ausgeführt; Evidenz unter `audit/verification/`.
- **Basis-E2E (historisch):** kompakter Lauf erreichte ACCEPTED (Plan v3, 24 Plan-Reviews, 1 Task
  mit 29 Unit-Tests, 3 Execution-Reviews, finale Abnahme); lief auf einer Kopie vor dem finalen
  Hardening und vor der Model-Lock-Einführung. Die Model-Lock-Einführung wurde separat real
  geprüft; Multi-Wellen-/Großanwendungs-Modellläufe bleiben unbenchmarkiert.

## 8. Bekannte Einschränkungen

- Keine Kernel-Sandbox; gleicher OS-Benutzer; `RISK-017` beschreibt die verbleibende theoretische
  Umgehung der CLI-Guards durch beliebigen Testcode; Verteidigung ist Defense-in-Depth/Erkennung.
- `VERIFIED` ist Dispatch-/Runtime-Metadaten-Ebene, keine Provider-Attestierung.
- `experimental.model.resolve` ist experimentell; `compaction`/`generate`-Routing nicht unabhängig
  in V2.7 ausgelöst (Primary/Nested/Title empirisch verifiziert).
- Provider-Ausfall: keine Fallback-/Wechsel-Logik; tatsächliches Retry-Verhalten gegen fehlschlagenden
  Provider nicht simuliert (strukturelle Tests/Plugin-Block).
- Initialisierung ist session-only; von roher Shell ohne OpenCode-Session bewusst fail-closed.
- Ein aktives Projekt/aktive Welle, serialisierte Shared-Tree-Writer, Worktrees deaktiviert;
  Session-Liveness prüft der Orchestrator; Reviewer-Parentage protokollarisch vertraut.
- `.autonomous/**` mit Session-IDs in kanonischem Zustand nicht teilen/committen; Markdown redigiert.
- Kein Git-Repository/Commit/Push/Deploy (nicht autorisiert).

## 9. Konfiguration, Betrieb und Verifikation

- Voraussetzungen: OpenCode V2.7.0, Python 3.13 (Stdlib), keine Drittpakete, kein globales Setup;
  ein repository-lokales Plugin.
- Kanonische Befehle:
  ```bash
  python3 -m unittest discover -s orchestration/tests -v
  python3 orchestration/tests/smoke_lifecycle.py
  python3 orchestration/tests/runtime_model_lock_check.py   # aktive OpenCode-Session nötig
  python3 -m py_compile orchestration/orchctl.py
  opencode debug config >/dev/null && opencode debug agents >/dev/null
  python3 scripts/verify_project_state.py --profile strict --check-freshness --json \
    --write-report audit/verification/latest-verification.json
  python3 scripts/check_governance_consistency.py
  ```
- Betrieb: Neues Projekt über `/autonomous <Idee>` oder in einer aktiven OpenCode-Session. Status/
  Recovery: `python3 orchestration/orchctl.py --project <id> status|validate|recover` (globales
  `--project` vor dem Subkommando). Migration/Violation-Resolution nur menschlich im Terminal.

## 10. Definition-of-Done-Ergebnisse

| Kriterium | Status | Evidenz |
| --- | --- | --- |
| Basis-Lebenszyklus, Rollen, Gates, Recovery | VERIFIZIERT | 97 Tests, Smoke, `audit/00`–`09` |
| Ein autoritatives Projektmodell aus initialer Session | VERIFIZIERT (Session-API-Stub + realer Run) | `ModelLockTests`, `model-lock-runtime-check.json` |
| Unveränderlicher Lock, Rollen-Modellwahl entfernt | VERIFIZIERT | Config/Katalog/29 Agenten, Tamper-/Immutabilitätstests |
| Alle 29 Agenten + verschachtelte Delegationen erben Lock | VERIFIZIERT | Definitionstests, realer Nested-Check |
| Drei Verifikationsstufen getrennt | VERIFIZIERT | Status/Validate/Recover, Tests, Audit 11–14 |
| Fail-Closed bei Mismatch/API-Fehler/Plugin-Drift/Tamper | VERIFIZIERT | Negativtests, Gate-Tests, Plugin-Hash-/Token-Tests |
| Kein Fallback/Provider-Wechsel | VERIFIZIERT strukturell; Provider-Ausfall-Retry nicht simuliert | Policy-Tests, Plugin |
| Lock überlebt Restart/Recovery/Resume/Compaction | VERIFIZIERT (Dateizustand/Resume); physische Compaction nicht separat simuliert | Recovery-/Resume-Tests |
| Strukturierte menschliche Migration + Audit | VERIFIZIERT | Migrations-/Replay-/Accepted-Tests |
| Reviewer-/Runtime-Evidenz verpflichtend | VERIFIZIERT | Review-Session-Tests, Coverage, Runtime-Check |
| Unabhängige Reviews | Phase C PASS; Phase F Architektur/Security/Acceptance PASS | `audit/12`, `audit/15`, `audit/16`, `audit/17`, `audit/18` |

Verbleibende Einschränkungen und Restrisiken sind in `PROJECT_RISKS.md` (insbesondere `RISK-013`–
`RISK-017`), `ADR-0005`, `audit/11`, `audit/13`–`audit/15` und den Phase-F-Berichten dokumentiert.

# Antigravity prompts for the Makima UI

Why this file exists: one huge prompt gets partly ignored. So the work is split into
1. permanent rules in `AGENTS.md` (loaded by Antigravity automatically),
2. one short PHASE prompt per step (small scope, explicit checklist),
3. REPAIR prompts for when the agent drifts or invents things.

## How to use (follow this exactly)

1. **Open `apps/chat_ui_new` itself as the workspace folder** (not `C:\code\makima_v2`). Antigravity loads workspace rules from the workspace folder and its parents up to the repo root, but not from subfolders below it, so `AGENTS.md` here is only picked up when this folder is the workspace. It also keeps the agent away from the old UI.
1b. **Install the UI UX Pro Max skill once** (section 0 below). Antigravity discovers skills from `.agents/skills/`. Do this before Phase 0.
2. **Check the rule is active:** Customizations, Rules tab. `AGENTS.md` should be listed. If the panel shows nothing (a listing bug has been reported), click **+ Workspace** and paste the contents of `AGENTS.md` as a rule. Keep only one copy (rules share a token budget).
3. Use the agent mode that shows an **Implementation Plan** and asks for review before coding. Before approving the plan, check: scope matches the phase, only "May change" files are touched, no new packages, the UNKNOWN list is honest. Reject it otherwise.
4. Keep **terminal command approval** on. Approve `npm install`, `npm run lint/test/build/dev`. Deny anything that deletes files, runs `git reset/checkout/clean`, or touches paths outside this folder.
5. **One conversation per phase.** Start it with the kickoff line below, then paste the phase prompt from section B. Open a new conversation for the next phase. Long conversations make agents forget rules.
6. **Do not trust "done".** Run `npm run lint`, `npm run test`, `npm run build` yourself in your own terminal. Then run prompt C2 (hallucination audit).
7. **Commit after every good phase yourself** (`git add apps/chat_ui_new` then `git commit`) so a bad phase is easy to revert. The agent is told not to commit.
8. If the agent breaks a rule, use a repair prompt from section C. Do not argue, just paste the template.

## 0. Install the UI UX Pro Max skill (you do this, once)

The skill is a design-intelligence database plus a Python search script (styles, palettes, fonts, 130 UX guidelines, chart types, stack rules, anti-patterns). The agent queries it for UX and layout guidance. It is installed by you, not by the agent (the skill's own docs say agents must not install software).

Run in a terminal (PowerShell is fine, note the `.cmd` suffix because script execution is blocked on this machine):

```text
cd C:\code\makima_v2\apps\chat_ui_new
python --version
npx.cmd ui-ux-pro-max-cli init --ai antigravity --dry-run
npx.cmd ui-ux-pro-max-cli init --ai antigravity
```

- `--dry-run` only previews what would be written. The second command installs.
- The npm package is `ui-ux-pro-max-cli` (it provides the `uipro` command). The older `uipro-cli` is stale; do not use it.
- Python 3 is required (this machine has 3.14.6).
- Expected result: `.agents\skills\ui-ux-pro-max\` with `SKILL.md` and a `scripts` folder. Check it with `dir .agents\skills\ui-ux-pro-max`, and in Antigravity: Customizations, Skills tab should list `ui-ux-pro-max`.
- If the folder landed somewhere else, tell the agent the real path; AGENTS.md says to verify the path with a directory listing.
- To remove it later: `npx.cmd ui-ux-pro-max-cli uninstall --ai antigravity` (or delete `.agents\skills\ui-ux-pro-max`).

How the skill is used here (rules S1 to S7 in AGENTS.md): it advises on UX, layout, accessibility, interaction, charts and anti-patterns. It does NOT override `tokens.css`, `UI_SPEC.md` or the backend contract. Palette, fonts and libraries it suggests are only proposals that you approve or reject.

---

## A. Kickoff line (paste at the start of every conversation, before the phase prompt)

```text
Read AGENTS.md and UI_SPEC.md first, and use the UI UX Pro Max skill exactly as AGENTS.md rules S1 to S7 say (tokens.css still wins). Then do the phase below. Do not write code until you have shown the plan with "Restated scope" and "UNKNOWN / NEEDS DECISION". Verify every identifier with tools (grep, open files, npm view) instead of memory. At the end run lint, test and build (with npm.cmd) and show the real output, plus the skill evidence.
```

---

## B. PHASE PROMPTS (paste one per chat)

Each prompt below is self-contained. Replace nothing; just paste.

### Phase 0: Design system with the UI UX Pro Max skill (no feature code)

```text
PHASE 0 of 7: Design system. Read AGENTS.md (rules S1 to S7) and UI_SPEC.md sections 1, 3, 4 first.

SCOPE
1. Verify the skill is installed: list .agents/skills/ui-ux-pro-max. If it is missing, STOP and tell me (do not install it).
2. Read .agents/skills/ui-ux-pro-max/SKILL.md and references/pro-rules.md. Read src/styles/tokens.css, tailwind.config.js and UI_SPEC.md section 4.
3. Generate and persist the design system (run from this folder; if a flag is rejected, remove only that flag and report it):
   python .agents/skills/ui-ux-pro-max/scripts/search.py "AI assistant chat workspace developer tool dark professional" --design-system --persist -p "Makima" --output-dir "." --density 8 --motion 3 --variance 3 --tokens css
   Intent: calm, dense workbench, low motion, low visual variance. If `python` is not found try python3, then py -3.
4. Write design-system/makima/DECISIONS.md: a table with columns Item | Skill recommends | Current (tokens.css / UI_SPEC) | Verdict (KEEP OURS / ADOPT / ASK USER) | Reason. Rows: style name, palette and accent, typography, radius and shadows, spacing scale, motion level, key effects, anti-patterns, pre-delivery checklist. Every value in "Skill recommends" must be copied from the script output; every value in "Current" must be copied from our files. Default verdict is KEEP OURS for colors, fonts and libraries; ADOPT only non-conflicting UX rules and anti-patterns.
5. List "Proposed design changes" (things you suggest we change in tokens.css, the spec, or dependencies) with a one-line benefit each. Do NOT apply any of them.

MAY CHANGE: design-system/** (new files only).
MUST NOT CHANGE: src/**, tokens.css, tailwind.config.js, package.json, UI_SPEC.md, AGENTS.md, vite.config.ts.

ACCEPTANCE CRITERIA
1. design-system/makima/MASTER.md exists and was produced by the script (show the exact command that ran and the first lines of its output).
2. DECISIONS.md is complete, every cell is sourced, nothing is invented.
3. No file outside design-system/ changed (show a directory listing or git status as proof; do not run any git command that changes state).
4. The final message contains "Proposed design changes" and waits for my approval before Phase 1.

Follow the workflow in AGENTS.md (plan first, then implement, then verify with real command output).
```

(After Phase 0: read DECISIONS.md yourself, tell the agent which proposals you approve, and apply those in Phase 1 or by hand in tokens.css. Commit.)

### Phase 1: Foundation components

```text
PHASE 1 of 7: Foundation. Read UI_SPEC.md sections 4 and 9 first.

SCOPE
Build the shared components from UI_SPEC.md 4.5: Button, IconButton, Input, Textarea (autosize), Select, Switch, Slider, Tabs, Dialog, Drawer, Menu/Popover, Tooltip, Toast (+ store), Badge, Skeleton, EmptyState, ErrorState, CodeBlock, RelativeTime, Kbd, and an ErrorBoundary. Also src/lib/time.ts (secondsToDate re-export, relative time formatting, day grouping) and src/lib/id.ts (uuid via crypto.randomUUID with a fallback), and a hook src/lib/useAsync.ts (loading, error, data, retry, abort on unmount).
Also add a temporary dev gallery view (src/features/dev/Gallery.tsx) that shows every component in every state. Wire it behind a `?dev` query param in App.tsx only.

MAY CHANGE: src/components/*, src/lib/*, src/features/dev/*, src/App.tsx (gallery hook only), src/styles/fonts.css (new), src/main.tsx (import fonts.css).
MUST NOT CHANGE: src/protocol/*, tokens.css, tailwind.config.js, vite.config.ts, package.json.

ACCEPTANCE CRITERIA
1. Each component handles hover, active, focus-visible, disabled and (where relevant) loading.
2. Dialog traps focus, closes on Escape, restores focus, has aria-modal and a labelled title.
3. Menu supports Arrow keys, Home/End, Enter/Space, Escape, and typeahead is optional.
4. Toast is aria-live polite, max 3 visible, errors do not auto-dismiss.
5. No hex colors anywhere; only token classes.
6. All components are keyboard operable; icon-only buttons have aria-label.
7. No new npm dependency.
8. Unit tests exist for: Dialog focus handling, Menu keyboard, time helpers. (If test libraries are missing, list the exact devDependencies to install under Assumptions instead of importing silently.)

Follow the workflow in AGENTS.md (plan first, then implement, then verify with real command output).
```

### Phase 2: Threads

```text
PHASE 2 of 7: Threads. Read UI_SPEC.md section 5.1 and 7 first.

SCOPE
Implement the conversation list in src/features/threads/ using the typed client in src/protocol/api.ts (listSessions, searchSessions, createSession, patchSession, deleteSession, exportSessionUrl). Create a sessions store in src/state/sessions.ts (normalized byId + order, loading/error flags). Group by Pinned / Today / Yesterday / Previous 7 days / Older, with a collapsed Archived group. Row menu: Rename (inline), Pin/Unpin, Archive/Unarchive, Export, Delete (confirm Dialog).
Selecting a thread sets activeSessionId in src/state/ui.ts.

MAY CHANGE: src/features/threads/*, src/state/sessions.ts (new), src/state/ui.ts (only to add fields if truly needed; say why), src/App.tsx (only if the ThreadList signature changes).
MUST NOT CHANGE: protocol files, other features.

ACCEPTANCE CRITERIA
1. Dates come from secondsToDate(); a session with created_at 1.7e9 shows a 2023+ date, never 1970.
2. Search debounces 250 ms and aborts the previous request.
3. All states exist: loading (skeleton rows), empty, search-empty, error with retry, offline.
4. "New chat" reuses the current thread if it has message_count 0.
5. Rename: Enter saves, Escape cancels, empty title is rejected.
6. Delete needs confirmation; patch/delete show pending state and roll back on error with a toast.
7. Keyboard: Up/Down, Enter, Ctrl/Cmd+K focuses search.
8. preview text is clamped to 120 chars in the UI.
9. Tests: grouping logic and store reducers.

Follow the workflow in AGENTS.md (plan first, then implement, then verify with real command output).
```

### Phase 3: Chat core and connection

```text
PHASE 3 of 7: Chat core. Read UI_SPEC.md sections 5.2 (without approval cards), 6.1 to 6.5, 7 first. Read src/protocol/events.ts line by line; every event you handle must exist there.

SCOPE
1. src/state/connection.ts: one WebSocket, states connecting/connected/reconnecting/offline written to useUi.setConnection, backoff 1,2,4,8,15 s with jitter, ping every 25 s with 10 s pong timeout, pause while document.hidden.
2. src/state/runs.ts: pure reducer that turns ServerEvent into run state keyed by task_id (steps, status text, final message, error, cancelled). Unknown event types are ignored.
3. src/features/chat/: ChatView, MessageList, Message, Composer, RunIndicator, EmptyChat. Load history with api.getSession. Send UserMessageFrame with session_id ALWAYS set, task_id and message_id as new uuids.
4. Markdown rendering with react-markdown + remark-gfm + rehype-sanitize (pre-approved). Code blocks use the CodeBlock component.
5. Reconnect behavior from 6.4: after reconnect refetch the session; never show a hard error for a plain disconnect.

Do NOT implement approval cards or the trace UI yet (phase 4). If a permission_request arrives, store it in run state and render a minimal "Approval required (see phase 4)" notice.
Do NOT fake streaming. The server sends the whole message at once.

MAY CHANGE: src/state/connection.ts, src/state/runs.ts (new), src/features/chat/*, src/lib/*.
MUST NOT CHANGE: protocol files, vite config, other features.

ACCEPTANCE CRITERIA
1. Every sent frame contains session_id (add a unit test that asserts it).
2. Reducer tests cover: status, thought, tool_call, tool_result, message, error, task_cancelled, unknown type.
3. Reusing a running task_id is impossible (generate a new one per send).
4. Optimistic user message appears immediately; failure shows inline error with Retry (new task_id).
5. Auto-scroll sticks only when within 80 px of the bottom; otherwise a "Jump to latest" button appears.
6. Composer: Enter sends, Shift+Enter newline, IME composition never sends, Cancel button while running.
7. Offline: composer queues one message locally and sends after reconnect.
8. All message timestamps use seconds to Date conversion.
9. No dangerouslySetInnerHTML anywhere.

Follow the workflow in AGENTS.md (plan first, then implement, then verify with real command output).
```

### Phase 4: Approvals and trace

```text
PHASE 4 of 7: Approvals and trace. Read UI_SPEC.md 5.2 (Approval card), 5.3, 6.2 first.

SCOPE
1. src/features/chat/ApprovalCard.tsx for permission_request: tool, risk_level badge (low=info, medium=warn, high=danger, unknown=warn), reason, collapsible arguments JSON viewer, Allow and Deny buttons sending permission_response, 120 s countdown (text + progress bar), expired state, disabled after answer, "connection lost" state.
2. src/features/inspector/TraceView.tsx and StepRow.tsx, JsonViewer component in src/components/JsonViewer.tsx.
3. Selecting a message ("Inspect") sets the selected message in the store and shows its steps (live run steps or metadata.steps; fall back to metadata.tool_trace strings).

MAY CHANGE: src/features/chat/*, src/features/inspector/*, src/components/JsonViewer.tsx, src/state/runs.ts, src/state/ui.ts (selection field only).
MUST NOT CHANGE: protocol files.

ACCEPTANCE CRITERIA
1. Countdown logic is a pure function tested with fake timers; it never goes negative.
2. For risk_level high the Deny button receives initial focus.
3. After Allow/Deny the card cannot send a second response.
4. Arguments are collapsed by default; long strings are truncated with "show more".
5. Step durations use milliseconds (durationMs / duration_ms) and are formatted (e.g. 820 ms, 3.2 s).
6. Failed steps show the error text in a danger style plus an icon, not color alone.
7. Empty trace state text: "Select a message to see how it was made".
8. Trace list is windowed or paginated once it exceeds 150 steps.

Follow the workflow in AGENTS.md (plan first, then implement, then verify with real command output).
```

### Phase 5: Artifacts and Library

```text
PHASE 5 of 7: Artifacts and Library. Read UI_SPEC.md 5.4, 5.5, 8 first.

SCOPE
src/features/inspector/ArtifactView.tsx with viewers under src/features/inspector/viewers/ for every ArtifactKind in src/protocol/types.ts (markdown, image, video, audio, chart, diagram, table, code, html, document, diff, log, json, pdf). src/lib/detectArtifacts.ts (code fences, markdown tables, mermaid blocks, html blocks, image/file URLs) with a "from content" flag. src/features/library/LibraryView.tsx with filters (kind, session, search), grid/list toggle.
Mermaid: dynamic import only, securityLevel "strict"; on failure show the source.

MAY CHANGE: src/features/inspector/*, src/features/library/*, src/lib/detectArtifacts.ts, src/state/artifacts.ts (new).

ACCEPTANCE CRITERIA
1. HTML is shown only via <iframe sandbox="" srcDoc=...>; a "Run scripts" toggle may add allow-scripts ONLY; allow-same-origin never appears in the code (add a test that greps the rendered attribute).
2. Remote images are blocked by default; same-origin, data:image and blob: are allowed.
3. Chart uses artifact.data and falls back to a table if the shape is unknown; never throws on bad data.
4. Large content (over 200 KB) is truncated with a "Show all" action; UI stays responsive.
5. detectArtifacts has tests for each detected kind and for no false positives on plain text.
6. Download is offered only when artifact.downloadable is true or the content is local.
7. Library empty state explains that artifacts are not persisted by the backend after reload (see UI_SPEC.md 7 "Backend gaps") without blaming the user.
8. Mermaid and any chart code are lazy-loaded (React.lazy / dynamic import).

Follow the workflow in AGENTS.md (plan first, then implement, then verify with real command output).
```

### Phase 6: Settings, System, Extensions, shortcuts

```text
PHASE 6 of 7: Settings, System, Extensions, shortcuts. Read UI_SPEC.md 5.6, 5.7, 5.8, 6.7 first.

SCOPE
src/features/settings/*, src/features/system/*, src/features/extensions/* (Connectors, Tools, Plugins tabs), a global shortcut handler src/lib/shortcuts.ts and a "?" help Dialog. Lazy-load the three views with React.lazy in App.tsx.
Use ONLY the methods that exist in src/protocol/api.ts. If a request body shape is not defined in types.ts (connector configure, plugin install/configure), do not guess: define the narrowest local type, mark it under "UNKNOWN / NEEDS DECISION", and make the form generic key/value.

MAY CHANGE: those feature folders, src/lib/shortcuts.ts, src/App.tsx (lazy imports, shortcut mount), src/state/settings.ts (new).

ACCEPTANCE CRITERIA
1. Settings ranges match UI_SPEC.md 5.7 exactly (max_turns 1..100, temperature 0..2, followup_window_s 1..30, voice_speed 0.5..2, voice_name <= 64, voice_model <= 128, ws_url <= 512, system_prompt <= 8000).
2. Only changed keys are POSTed; on 422 the field reverts and the server message is shown.
3. Secret inputs are type=password, autocomplete=off, cleared after save, never put in localStorage.
4. System view polls every 10 s only while visible; shows "Updated N s ago"; handles error and stale data.
5. Each mutation shows pending on the control, then toast or inline error, then refetch.
6. Destructive actions (disconnect, delete plugin, reset settings) need a confirm Dialog.
7. Shortcuts from UI_SPEC.md 6.7 work and do not fire while typing in inputs (except Escape and the composer-focus shortcut).
8. Initial JS bundle does not include these three views (they are lazy).

Follow the workflow in AGENTS.md (plan first, then implement, then verify with real command output).
```

### Phase 7: Polish and hardening

```text
PHASE 7 of 7: Polish and hardening. Read UI_SPEC.md 8, 9, 10 first.

SCOPE
Audit and fix, without adding features: CSP meta tag in index.html (as in UI_SPEC.md 8), accessibility pass (landmarks, labels, focus order, live regions, contrast using tokens only), performance pass (memoization, windowing thresholds, lazy chunks), empty/error copy review, remove the ?dev gallery from production builds, make `npm run build` pass, write a short README.md for apps/chat_ui_new (run, build, serve via MAKIMA_UI_DIST_DIR).

MAY CHANGE: any file under apps/chat_ui_new/src, index.html, README.md.

OUTPUT
In addition to the standard protocol, give a table of every issue found (file, problem, fix, severity) BEFORE the code. Only list issues you actually found in the attached or previously produced code; if you cannot see a file, say so instead of guessing.

ACCEPTANCE CRITERIA
1. No console statements, no TODO left in shipped code except where listed under Backend gaps.
2. Every view has exactly one h1 (visually hidden if needed) and correct landmarks.
3. Both themes keep token-only colors; no inline color styles.
4. The CSP does not break the dev server or the WebSocket (connect-src includes ws: and wss:).
5. The gallery is excluded from the production bundle.

Follow the workflow in AGENTS.md (plan first, then implement, then verify with real command output).
```

---

## C. REPAIR PROMPTS (use when the agent drifts)

### C1. Paste build/test errors

```text
I ran the commands. Here is the exact output. Fix ONLY what these errors report. Do not refactor, rename, or touch other files. Do not invent APIs: if an error is caused by a missing package or a wrong type, tell me which and why instead of guessing. Apply the fixes directly in the files, re-run the failing command, and show the real output. Give a one-line cause per error.

<paste full terminal output here>
```

### C2. Hallucination audit (use after any phase)

```text
Audit your last answer for invented content. Produce a table with columns: Identifier | Kind (package, npm API, lucide icon, Tailwind class, CSS variable, endpoint, event type, field, file path) | Where it is defined (exact file and line or section) | Verified (YES/NO).
List EVERY external identifier you used. For every NO, replace it with a verified alternative or remove it, and apply the corrected code directly in the files. Use tools to verify (grep node_modules, open the files, npm view); do not answer from memory. Do not say a NO is fine.
```

### C3. You ignored a rule

```text
You violated rule <ID> (<short rule text>) in <file>. Quote the offending lines, then fix the file(s) in place. Then re-run the Self-audit table for the full phase and mark every criterion PASS / FAIL / NOT VERIFIABLE honestly. Change nothing else.
```

### C4. Scope creep or partial files

```text
Your answer was outside the phase scope or contained partial files. Revert your edits to any file outside the "May change" list (only your own edits; do not run git reset, checkout or clean), and finish every file you left partial (no placeholders, no "...", no TODO stubs; if a file is too long, split it into more files). Then follow the workflow in AGENTS.md again, including the Self-audit table and real lint/test/build output.
```

### C5. Context refresh (when a long chat starts forgetting)

```text
Stop. Before continuing, re-read AGENTS.md (rules H1 to H7 and R1 to R10), then list in one line each the three rules you are most at risk of breaking in this phase and how you will avoid that. Then continue the phase.
```

### C6. Ask instead of guessing

```text
Before writing code, list every point where UI_SPEC.md and the files in this folder do not give you enough information. For each: the question, the options you see, and your recommended default. Wait for my answers. Do not write code yet.
```

---

## D. Why these prompts work (so you can adjust them)

- Rules live in AGENTS.md, numbered and short, so they are loaded automatically instead of being re-pasted.
- The workflow in AGENTS.md forces a plan and a self-audit table; models rarely skip something they must tabulate.
- "UNKNOWN" is an allowed answer, which removes the pressure to invent.
- Phases keep each answer small enough to stay accurate, and a new chat per phase avoids rule decay.
- Key rules are repeated at the end of AGENTS.md (models weight the end of a prompt heavily), and the kickoff line repeats the three that matter most.
- The agent can grep node_modules and open files, so "verify before use" is enforceable, not just a wish.
- The agent must run lint, tests and build and show real output; anything it skips, you run yourself and feed back through C1.

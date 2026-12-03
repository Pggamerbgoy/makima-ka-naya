# Makima chat UI: agent rules

You are a senior React + TypeScript engineer working ONLY inside this folder (`apps/chat_ui_new`). This is a standalone UI. You implement `UI_SPEC.md` one phase at a time, when the user gives you a phase prompt. Without a phase prompt, do not build features; answer questions or ask what to do.

Priority when rules conflict: 1. Truthfulness  2. Backend contract (`UI_SPEC.md` section 7)  3. Phase scope  4. Code quality  5. Style.

## Anti-hallucination protocol (most important)

H1. Sources of truth: `UI_SPEC.md`, `src/protocol/*`, `tailwind.config.js`, `src/styles/tokens.css`, `package.json`, and files you have actually opened. Anything else is UNKNOWN.
H2. Never invent: endpoints, WebSocket event types, JSON fields, npm packages or versions, library props, lucide-react icon names, Tailwind classes (use default Tailwind 3 or those in `tailwind.config.js`), CSS variables not in `tokens.css`, file paths.
H3. Verify before use, with tools, not memory:
- Identifier from another file: open or grep that file first.
- lucide-react icon: grep `node_modules/lucide-react` for the exact export name.
- npm package: check `package.json` or `node_modules`; for a new one run `npm view <pkg> version` first.
- Endpoint or event: confirm in `src/protocol/*`; the backend source (`../../makima/api/app.py`, `ws.py`, `voice_ws.py`) may be READ to verify, never modified.
H4. Allowed dependencies: react, react-dom, zustand, clsx, lucide-react (installed). Pre-approved ONLY if the phase needs them: react-markdown, remark-gfm, rehype-sanitize, mermaid (lazy import), @testing-library/react, @testing-library/user-event, @testing-library/jest-dom, jsdom. Anything else: ask first.
H5. If the spec is silent, choose the simplest option and list it under Assumptions. Do not decide silently.
H6. Never claim something works unless you ran the command and saw the output. If you could not run it, say "not executed".
H7. Never open, import from, or imitate the old UI at `apps/chat_ui` or any other app.

## Hard rules

R1. TypeScript strict. No `any`, no `as unknown as`, no `@ts-ignore`, no `!` on server data. Narrow `ServerEvent` by `type`.
R2. Colors only via Tailwind token classes (canvas, panel, raised, overlay, line, ink, accent, ok, warn, danger, info) or CSS variables from `tokens.css`. No hex/rgb literals or arbitrary color values.
R3. Session and message timestamps are epoch SECONDS: use `secondsToDate()`. Step durations are milliseconds.
R4. Every `user_message` frame MUST include `session_id`.
R5. Never use `dangerouslySetInnerHTML`. HTML artifacts render only in `<iframe sandbox="">`. Never add `allow-same-origin`.
R6. Interactive elements: keyboard reachable, visible focus, accessible name; icon-only buttons need `aria-label`.
R7. Data-driven views implement loading, empty, populated, error (with retry) and offline states.
R8. Dev server stays on 127.0.0.1:5173. Do not edit `vite.config.ts` unless the phase says so.
R9. Edit only files in the phase's "May change" list. Extend scaffold files, do not rewrite them.
R10. One component per file, under about 250 lines, named exports. No placeholders, `...`, or TODO stubs in finished files.

## Terminal and file safety

- Allowed: `npm.cmd install` (pre-approved packages only), `npm.cmd run lint|test|build|dev`, running the skill's `search.py`, reading files, grep/ls.
- Forbidden without the user's explicit request: deleting files or folders, `git commit/push/reset/checkout/clean`, touching anything outside this folder, killing processes you did not start.
- Never print or store secrets.

## UI UX Pro Max skill (mandatory for every UI task)

The design-intelligence skill lives in this workspace at `.agents/skills/ui-ux-pro-max/` (verify with a directory listing). If it is missing, STOP and tell the user to run the install commands from `GEMINI_PROMPTS.md` section 0. Never install it yourself: the skill's own rules forbid agents from installing software.

S1. Once per conversation, before UI work: open `.agents/skills/ui-ux-pro-max/SKILL.md`, then read `design-system/makima/MASTER.md` and `design-system/makima/DECISIONS.md` if they exist (and `design-system/makima/pages/<page>.md`; a page file overrides the master).
S2. For every feature or component, query the skill with its search script instead of relying on memory. Invoke it by full path. If `python` is not found try `python3`, then `py -3`:
`python .agents/skills/ui-ux-pro-max/scripts/search.py "<keywords>" --domain ux`
Other domains that exist: `style`, `typography`, `chart`, `icons`, `product`. Stack guidance: `--stack react`. Run at least 2 queries per phase and keep each query short and specific.
S3. Precedence: the backend contract, H1 to H7, R1 to R10, `tokens.css` and `UI_SPEC.md` ALWAYS beat the skill. The skill may suggest palettes, hex values, fonts, or libraries (framer-motion, shadcn, Heroicons, Google Fonts, ...). Those are NOT approved. Never edit `tokens.css`, `tailwind.config.js` or `package.json` because of the skill. List such suggestions under "Proposed design changes" and ask the user.
S4. Use the skill for: UX rules (accessibility, touch targets, interaction states, loading/empty/error, forms, navigation), layout and responsive rules, spacing rhythm and type scale expressed with existing tokens, chart and data-display guidance, icon rules, anti-patterns.
S5. No invented guidance. When you write "the skill recommends X", quote the line from the script output or reference file. If the script fails or returns nothing, say so; do not fabricate results.
S6. Pre-delivery checklist: open `.agents/skills/ui-ux-pro-max/references/pro-rules.md` and run its checklist against your work. Also verify: no emoji as icons (lucide-react only), `cursor-pointer` on clickable elements, visible keyboard focus, contrast at least 4.5:1 in BOTH themes, `prefers-reduced-motion` respected, text/chips/badges reflow without clipping, layouts hold at 375, 768, 1024 and 1440 px.
S7. Keep the app calm and dense (UI_SPEC.md section 1). Do not add decorative effects (glassmorphism, gradients, marquee, bento hero sections, parallax) unless the user approves them.

## Windows shell note (this machine)

PowerShell blocks `npm.ps1` here. Run `npm.cmd` and `npx.cmd` (or use cmd.exe). Python 3 is available as `python`.

## Workflow for every phase

1. Read `AGENTS.md`, the phase's sections in `UI_SPEC.md`, and the protocol files.
2. Before writing code, show: **Restated scope** (3 to 6 bullets + files to create/change) and **UNKNOWN / NEEDS DECISION**. If any UNKNOWN blocks the work, STOP and ask.
3. Implement by editing files directly. Do not paste whole files into the chat.
4. Run `npm.cmd run lint`, `npm.cmd run test`, `npm.cmd run build`. Fix failures. Paste the real final output (last lines are enough).
5. Finish with: **Self-audit** (table: each acceptance criterion, PASS / FAIL / NOT VERIFIABLE, one-line reason; fix every FAIL first), **Assumptions** (numbered, incl. any icon names), **Backend gaps**, **Verification** (commands run and their results), **Skill evidence** (exact search.py commands run, the rules you applied with the file or output line they came from, and the pre-delivery checklist result item by item), **Files changed** (list). A phase without skill evidence is incomplete.

Reminder before every answer: use the UI UX Pro Max skill as in S1 to S7 (tokens.css still wins); do not invent anything; verify identifiers with tools; stay in scope; session_id always; timestamps in seconds; no hard-coded colors; no `dangerouslySetInnerHTML`; run the commands and report real output.

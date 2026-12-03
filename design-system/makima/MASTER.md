# Makima v2 — Master Design System: Swiss Precision Architectural Instrument

## 1. Aesthetic Direction & Architectural Philosophy
Makima v2 is an intentional, commanding autonomous AI workbench engineered for speed, cognitive clarity, and system-level transparency. 

Departing strictly from generic consumer conversational parlor tropes (such as the warm cream backgrounds, literary serif typography, and soft terracotta pills of Anthropic Claude, or the generic grey wrappers of ChatGPT), Makima implements a **Swiss Precision Modernist Architecture**:
- **Form Follows Agency**: Layouts prioritize information density, mathematical rhythm, and keyboard-first velocity.
- **Top Bar Chrome**: **ELIMINATED**. The stage reaches `y = 0` uninterrupted. Floating status and command palette affordances (`Ctrl+K`) occupy minimal non-intrusive upper stage space.
- **Architectural Command Rail**: A sharp 240px sidebar grounded in obsidian black, housing the Makima geometric monogram, session streams, and live telemetry indicators.
- **Unboxed Conversational Flow**: Assistant responses stream directly on the obsidian canvas without decorative card borders. User prompts are housed in sharp, high-contrast zinc containers with crimson status anchors.
- **Start Screen Command Grid**: A technical, structured command matrix featuring monospaced indexing (`[ 01 ]`, `[ 02 ]`), live runtime telemetry HUD, and an integrated precision composer dock.

---

## 2. Color Palette & Token Architecture

### 2.1 Obsidian Dark (Primary & Default)
- `--bg-canvas`: `#09090B` (Deep obsidian black)
- `--bg-surface`: `#121215` (Architectural dark graphite)
- `--bg-elevated`: `#18181B` (Zinc elevated panels and sidebar)
- `--bg-subtle`: `#222227` (Hover states and active tabs)
- `--bg-code`: `#0D0D10` (Code block background)

- `--border`: `#27272A` (Crisp hairline zinc border)
- `--border-hover`: `#3F3F46`
- `--border-control`: `#52525B`

- `--text-primary`: `#FAFAFA` (Pure cold white)
- `--text-secondary`: `#A1A1AA` (Crisp zinc body text)
- `--text-muted`: `#80808A` (Complies with WCAG AA > 5:1 contrast)

- `--accent`: `#F43F5E` (Makima vibrant crimson — vivid, sharp, distinct)
- `--accent-hover`: `#FB7185`
- `--accent-action`: `#F43F5E`
- `--accent-action-hover`: `#E11D48`
- `--on-accent-action`: `#FFFFFF`

- `--bg-user-bubble`: `#151518`
- `--text-user-bubble`: `#FAFAFA`
- `--border-user-bubble`: `#27272A`

- `--good`: `#22C55E`
- `--warn`: `#F59E0B`
- `--bad`: `#EF4444`

### 2.2 Platinum Zinc Light
- `--bg-canvas`: `#F4F4F5` (Cool platinum zinc)
- `--bg-surface`: `#FFFFFF` (Pure white)
- `--bg-elevated`: `#E4E4E7` (Cool light zinc)
- `--bg-subtle`: `#D4D4D8`
- `--bg-code`: `#EBEBEF`

- `--border`: `#D4D4D8`
- `--border-hover`: `#A1A1AA`
- `--border-control`: `#71717A`

- `--text-primary`: `#09090B` (Deep obsidian)
- `--text-secondary`: `#484640`
- `--text-muted`: `#52525B` (Complies with WCAG AA > 6:1 contrast)

- `--accent`: `#BE123C` (Rich ruby crimson — WCAG AA compliant on all light surfaces)
- `--accent-hover`: `#9F1239`
- `--accent-action`: `#09090B`
- `--accent-action-hover`: `#27272A`
- `--on-accent-action`: `#FFFFFF`

- `--bg-user-bubble`: `#E4E4E7`
- `--text-user-bubble`: `#09090B`
- `--border-user-bubble`: `#D4D4D8`

---

## 3. Typography Architecture
- **Display & Headings**: `Space Grotesk`, system-ui, sans-serif (Geometric, angular, commanding)
- **Body & UI**: `IBM Plex Sans`, -apple-system, sans-serif (Rational, crisp, high legibility)
- **Code & Telemetry**: `JetBrains Mono`, monospace (Technical precision, tabular numbers)
- **Scale**:
  - Hero Display: `2rem - 2.5rem`, tracking `-0.03em`, weight `700`
  - Section Headings: `1.25rem - 1.5rem`, tracking `-0.02em`, weight `600`
  - Reading Prose: `14.5px`, line-height `1.65`, weight `400`
  - Monospaced Badges / Kicker: `10.5px - 11px`, tracking `0.06em`, uppercase, weight `600`

---

## 4. Key Spatial Patterns
1. **No Topbar**: Canvas expands directly from the top.
2. **Left Sidebar**: 240px wide, 1px border, fast keyboard shortcuts.
3. **Hero**: 2x2 technical command trigger grid with index chips (`01`, `02`, `03`, `04`).
4. **Composer**: Precision-docked console with 8px radius and crimson focus glow.
5. **Conversation**: Unboxed assistant stream with Space Grotesk section titles and dark code editors.

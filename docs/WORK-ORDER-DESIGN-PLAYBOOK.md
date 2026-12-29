# Work Order: Cyberdeck App Store (Linux) Design Playbook Redesign

## 1. Objective & Scope
Complete Design Playbook compliance for Cyberdeck App Store for Linux (`venuspcs/cyberdeck-app-store`, Python + HTML/CSS/JS Web UI) per Apple HIG, Material 3, Fluent 2, Carbon, Atlassian, and Ant Design.
- **Leading system:** Fluent 2 (spacing, desktop density) with Material 3 responsive breakpoints.
- **Preserved functionality:** Store browsing, Cyberdeck & system categories, search, app details, installs/updates, system updates, signed release catalog verification, and Why It's Free.
- **Free app CTA:** Keep the prominent `"Help me keep this free - Sponsor Now"` CTA linking to `https://github.com/sponsors/venuspcs` in `README.md`.
- **Delivery:** Commit to branch `design-playbook-redesign` and open a Pull Request. Do not merge, tag, or publish.

## 2. Design System & Requirements
- **Theme Toggle:** Replace the sidebar theme dropdown with an accessible Theme Toggle button (`#theme-toggle`) showing the mode the user switches TO (`"Dark Mode"` while in Light, `"Light Mode"` while in Dark), defaulting to system `prefers-color-scheme` and saving to `localStorage` + `/api/settings`.
- **200% Text Scaling & Responsive Gate (Playbook §3–13):**
  - Replace fixed-pixel `line-height` rules with unitless line-heights so 200% text scaling never overlaps or clips.
  - Zero horizontal page scrolling at 320 px (400% zoom), 375 px, 768 px, 1280 px, and 1440 px in both Light and Dark themes.
  - Visible `:focus-visible` ring (`2px solid var(--focus)`), >= 40–44 px touch targets, and `prefers-reduced-motion` support.

## 3. Implementation Plan
1. Update `cyberdeck_app_store/web/index.html` and `app.js` to replace `#theme-select` with `#theme-toggle`.
2. Update `cyberdeck_app_store/web/app.css` to convert fixed-pixel `line-height` values to unitless ratios and add 320 px / `overflow-x: clip` / `:focus-visible` / `prefers-reduced-motion` safeguards.
3. Verify Python syntax, catalog loading, and live server responses.

## 4. Verification & 14-Point Design Playbook Gate
- Run live local server and capture Light & Dark screenshots via headless Chrome CDP at 320 px (400% zoom), 375 px, 768 px, 1280 px, 1440 px, 200% text scaling, and keyboard focus check, verifying `scrollWidth <= clientWidth`.
- Visually inspect screenshots and save them in `docs/screenshots/design-playbook-gate/`.
- Run secrets scan & static security check.

## 5. Rollback & Release Gate
- Changes live solely on branch `design-playbook-redesign` in `venuspcs/cyberdeck-app-store`.
- Open a PR for Richard's review; do not merge or publish.

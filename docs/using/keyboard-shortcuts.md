---
description: Keyboard support in the NosoGraph dashboard — the Ctrl/⌘+K command palette, focus handling, and scroll-region keys.
---

# Keyboard shortcuts

The local dashboard at `http://127.0.0.1:8000` is usable without a pointer. This
page lists the keyboard support that ships with it. Nothing here needs a
configuration flag.

!!! note "Research use only"
    Keyboard shortcuts are a navigation convenience. They do not change what the
    dashboard computes, and computational output is not medical advice.

## Command palette (Ctrl+K / ⌘+K)

Press ++ctrl+k++ (or ++cmd+k++ on macOS) anywhere in the dashboard to open the
command palette. It is the fastest way to reach any part of the long single-page
workspace.

The palette searches five groups:

| Group | What it contains |
|-------|------------------|
| **Recent** | Your last five commands, remembered in this browser |
| **Sections** | Workspace, modules, knowledge graph, corpus health, conditions, evidence, compare, analytics, export, jobs |
| **Research tools** | The satellite pages: patient matching, lead optimization, spatial omics, target agent, pharmacogenomics |
| **Actions** | Focus the disease selector, toggle navigation, refresh corpus health, check API health, open API docs |
| **Diseases** | Switch the selected disease without using the top-bar picker |

Matching is fuzzy: type `cond comp` to reach *Compare conditions*, or `ev exp`
to reach *Evidence Explorer*. Matched characters are underlined in each result.

### Keys inside the palette

| Key | Action |
|-----|--------|
| ++arrow-down++ / ++arrow-up++ | Move through results (wraps at both ends) |
| ++home++ / ++end++ | Jump to the first or last result while the search box is empty |
| ++enter++ | Run the highlighted command |
| ++tab++ / ++shift+tab++ | Cycle between the search box and the close button |
| ++esc++ | Close the palette and return focus to where you were |
| ++ctrl+k++ / ++cmd+k++ again | Close the palette |

Clicking the dimmed backdrop also closes the palette. While it is open the page
behind it is inert, so screen readers and the Tab key stay inside the dialog.

## Focus and navigation

- The first ++tab++ reaches **Skip to content**, which moves focus straight to
  the main landmark.
- On narrow screens the navigation collapses behind the menu button. ++esc++
  closes it and returns focus to that button; activating a link also returns
  focus there so it is never lost.
- The active section link is announced with `aria-current`, not only styled.

## Scrollable table regions

The corpus table and other scrollable table wrappers are focusable regions. When
the region itself has focus (not a control inside it):

| Key | Action |
|-----|--------|
| ++arrow-down++ / ++arrow-up++ | Scroll vertically |
| ++arrow-right++ / ++arrow-left++ | Scroll horizontally |
| ++home++ | Jump to the start |
| ++end++ | Jump to the end |

## Motion and contrast

- All animation honors `prefers-reduced-motion`; transitions are reduced to
  near-zero and smooth scrolling is disabled.
- Focus rings are drawn with `:focus-visible`, so pointer users do not see them
  but keyboard users always do.
- The dashboard does not use single-letter shortcuts. Typing in a search or form
  field is never intercepted; only the modifier chord (Ctrl/⌘+K) opens the
  palette.

## See also

- [Web interface](web.md) for running the dashboard
- [Evidence Explorer](evidence-explorer.md) for the claim-to-source workflow

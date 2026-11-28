# host-headroom brand

The look every page, picture and video follows. The website's tokens live in
`site-src/site.css`; this file says what they are for.

## Colors

The page itself follows the system's light or dark setting. The band does not: it is
always dark.

| Role | Light mode | Dark mode |
| --- | --- | --- |
| Page background | `#fbfbfd` | `#16181c` |
| Surface (boxes, diagram) | `#ffffff` | `#1d2025` |
| Ink (text) | `#1d1d1f` | `#f5f5f7` |
| Muted text | `#6e6e73` | `#a1a1a6` |
| Rules and borders | `#d2d2d7` | `#33363d` |
| Code background | `#f2f2f5` | `#1f2227` |
| Blue (links, accents) | `#0071e3` | `#4ba3ff` |
| Green (ok, room) | `#1a7f37` | `#56d364` |
| Amber (warning) | `#9a6700` | `#e3b341` |
| Red (problem) | `#cf222e` | `#ff7b72` |

The band, the same in both modes:

| Role | Value |
| --- | --- |
| Band, top right (lightest) | `#1e3a66` |
| Band, middle | `#152a4a` |
| Band (main) | `#0f1d33` |
| Band, bottom left (darkest) | `#0b1526` |
| Text on the band | `#ffffff` |
| Body text on the band (lede, nav links) | `#c9d6ea` |
| Quiet text on the band (facts) | `#9fb0c8` |
| Blue on the band (eyebrow, links) | `#4ba3ff` |
| Rules on the band | `rgba(255,255,255,.14)` |
| Buttons on the band | solid `#0071e3`, white text |
| Note cream | `#f8f5ee`, text `#1f2a24` |
| Panel cream (card pictures, banner) | `#faf8f2` |

## Type

- **Headlines:** system sans (Inter in card pictures), weight 800, tight: letter
  spacing about -0.035em.
- **Body:** system sans, 18px on the site, never smaller.
- **Labels and notes:** monospace (JetBrains Mono in card pictures, the system
  monospace on the site), caps, wide spacing (0.14em).
- The site loads no webfonts. The README banners are SVG images on GitHub, so they
  use `-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif`.

## The band

The top of every page sits on a dark navy band:

```css
background: radial-gradient(110% 130% at 88% 0%, #1e3a66 0%, #152a4a 40%, #0f1d33 72%, #0b1526 100%);
```

- It holds the nav and the page head (eyebrow, headline, lede, and on the home page
  the install command, the Claude Code link and the facts row).
- It is always dark, also in light mode.
- On the home page the band runs about 100px past the hero text, and the hero
  animation pulls up over its bottom edge, keeping its shadow.
- Below the band: the light (or dark) pages as they are, ruled, almost no cards.

## Pinned notes

- Blue (`#0071e3`, white text) or cream (`#f8f5ee`), tilted 3 to 4 degrees (blue -4,
  cream +3), radius about 14px, a soft shadow.
- A mono label in caps (`FIX 1`) over one bold line.
- Every note is a real line from the tool's output or the article, never made up.
- Decoration only: `aria-hidden="true"`, and never over the part of a picture that
  carries the point. On phones they shrink so they never cause sideways scrolling.

## The green pill

- One `ROOM FOR N` pill: `#1a7f37`, white, weight 800, fully rounded, with a soft
  glow: `0 0 0 8px rgba(86,211,100,.22), 0 0 26px 8px rgba(86,211,100,.35)`.
- Never more than one per view.
- The card picture is the one exception to the color: its pill is blue, glowing blue,
  so the picture stays one color family.

## Card pictures

- 1200 x 630. The name and the question on the left, a drawn cream panel on the
  right (Memory and Disk meters with blue fills), at most two pinned notes.
- The website's link preview is `docs/assets/social-card.jpg`; the same picture can be
  uploaded as the GitHub repository's social preview (in the repository
  settings).
- Source: [`assets/card/render.cjs`](assets/card/render.cjs). Its header says how to
  run it and convert the result to JPEG. Any Chrome it launches must pass
  `--disable-features=MacAppCodeSignClone`.

## README banners

`assets/banner-*.svg`: the band, the Ceiling mark (white strokes, a `#4ba3ff` arrow),
`host-headroom` in weight 800, the tagline, and a cream panel with the meters and the
green pill. The light and dark files look the same, since the band is always dark;
the mobile files are a narrower layout.

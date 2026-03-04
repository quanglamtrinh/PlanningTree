# PlanningTreeCodex — Claude Configuration

## Design Context

### Users

Developers and builders working alongside an AI coding agent on large, multi-step tasks. Single-user, local-first environment. Users are technical — comfortable with concepts like trees, gates, orchestrators, and version history. They use this tool in focus sessions: they need to track complex state, make decisions, and trust that the system is behaving correctly.

**Job to be done:** Break a large, ambiguous goal into a controlled tree of executable nodes — plan, inspect, run, and recover safely.

**Emotional goals:** Feel calm and in control. The interface should project reliability. No anxiety about losing work or missing state.

---

### Brand Personality

**Three words:** Calm, precise, trustworthy.

This is a focused professional tool — like a well-made engineering notebook. It should feel quiet and confident, not flashy. Tone is serious but not cold. Decisions are considered and visible.

---

### Aesthetic Direction

**Primary reference:** Linear / Notion — clean modern productivity UI, strong typographic hierarchy, subtle use of color, generous whitespace.

**Existing foundation to build on:**
- Warm parchment/paper palette: `#f2f1e8`, `#f8f5e6`, `#f4efdf`, `#f2ecdc`
- Blue accent: `#4258bf` / `#354c9e`
- System fonts: Segoe UI, Noto Sans
- Border radius: 8–14px; pill shapes for chips and status

**Theme:** Light mode (primary) + dark mode support. Dark variant must feel equally considered — not just an inverted light mode. Dark background should be a deep neutral (not pure black), preserving the "paper" warmth at lower luminance.

**Anti-references:** Avoid loud SaaS dashboards with gradients and neon accents. Avoid cluttered "tool" UIs with no visual hierarchy. Avoid aggressive status colors.

---

### Design Principles

1. **Calm over loud.** The interface recedes so the task tree takes focus. No aggressive colors, distracting animations, or unnecessary chrome. Everything earns its presence.

2. **Density with breathing room.** Technical users need information density, but not overwhelm. Use whitespace deliberately — group related elements, give actions room to be read.

3. **Trustworthy feedback.** Status indicators, loading states, and error messages must be immediate, legible, and unambiguous. WCAG AA contrast (4.5:1 for normal text, 3:1 for large text/UI) at all times, in both themes.

4. **System consistency.** Spacing, border-radius, typography, and color follow a coherent scale. No one-off magic numbers. Components feel like they belong to the same family.

5. **Dark mode parity.** Dark theme is a first-class experience. Use deep warm neutrals (not pure black), keep accent hues consistent, and ensure the graph/tree visualization remains legible and visually clear in both modes.

# Additional research themes

The registry loads optional `*.yaml` files in this directory at startup. A missing
or empty directory does not change the three built-in schemes. Restart the
process after editing a file. A duplicate or malformed registration is logged
and skipped, and cannot override a built-in scheme.

A minimal example (not an enabled theme):

```yaml
id: example_theme
name: Example Research Theme
enabled: false
description: What this theme tracks
watchlist:
  - symbol: EXAMPLE.NS
    name: Example Limited
    sectors: [example_sector]
    rationale: Explain the documented theme exposure here.
    evidence: Summarize the relevant filing or policy document.
    source: https://example.com/filing
    last_verified: "2026-12-21"
```

IDs must be lowercase and can contain letters, digits and underscores. Each
file defines a single scheme. You may also declare `sources`, `keywords`,
`entities`, `industries`, `event_taxonomy`, and `rules` from the
`SchemeConfig` schema. Symbols and source IDs must be unique within a theme;
the same stock can appear in separate themes. Do not put credentials in YAML.
Registering a theme does not grant Telegram access or deploy it to production.

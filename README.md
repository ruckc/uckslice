# uckslice

Web-based slicer for two printers (Ender 5 + Microswiss NG DD / SKR Mini E3 v3 + CR Touch; Snapmaker 2.0 A350)
with brick-layer slicing, pushing sliced G-code to OctoPrint via per-user API keys.

- Engine: OrcaSlicer CLI (pinned build with native brick layers), pluggable engine interface
- UI: SvelteKit 3 + @ruckc/truss-ui
- Deploy: docker compose on 192.168.23.78 (arm64). OctoPrint at /a350 and /ender5
- Work is tracked in GitHub issues.

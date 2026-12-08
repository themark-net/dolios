# dolios operator GUI (Tauri 2)

Native operator window is the main interface. Linux first. Not Electron. Not Chrome-to-localhost.

CLI prefers gui/operator/src-tauri/target/{release,debug}/dolios-operator when present.
Otherwise scripts/dolios-gui.py: PyGObject WebKit2 if already on the box (native window (webkit)),
else stdlib tkinter (native window (tk)) with the same IA. pywebview is DOLIOS_GUI_DEV=1 only.

Window chrome: sidebar Loop / Engine / Stage / Attach (Org omitted if unused);
Loop paints a how-to plus LOCAL COMPUTE | CLOUD ORCHESTRATION + MODULES; title dolios; Attach grok / Attach opencode live on the Attach tab.

Runs (tab under Loop) draws the lane graph from local Phoenix. Design: docs/design/LANE-GRAPH-IA.md. Hover a lane, click for the outline, Open in Phoenix for the trace.

Same IA: chips bind ./dolios status live (missing not unknown). Tape READY|SKIP|FAIL.
continue/agent-cage is FAIL plus: dolios harness use grok. Buttons disabled. No fallback spawn.

# Stage 6 - Packaging, integration and publication
Status: IN_PROGRESS
Base: 298baaafc80b40c28a6d025ceb12bc4bb263e2f0
Scope: YI-14/15 preview build and installation independent of MellowCodex runtime. Customer acceptance pending; stage5 advanced gaps remain.
NEXT: lock build dependencies, build wheel and Windows installer, verify installation and external API/MCP, authorized external project read-only, Git publication.
Preview source prepared. Build from exact committed Git archive; isolated Python install; no release declared yet.
a1 installed and indexed successfully; launcher readiness failed: Windows venv wrapper PID differs from actual Python PID (25056 vs 18152 observed). a2 uses unique startup nonce and authenticated instance identity; no PID equality. Preserve a1 unchanged. NEXT build a2 and installed acceptance.
Owner requirement: Windows AND Linux. Shared wheel/build/installer; pywin32 conditional, XDG data directory, POSIX private launch state and detached session. Linux runtime not yet available (Docker engine stopped; no general WSL distro). a2 built but not installed; a3 supersedes it for cross-platform acceptance. No final release claimed.

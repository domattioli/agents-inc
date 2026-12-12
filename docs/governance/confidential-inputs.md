# Confidential inputs and optional providers (D94)

Confidential inputs may reach optional providers only after explicit per-workspace authorization. An install-time `all` choice authorizes ordinary work in every workspace but never confidential inputs. Under `all`, keep confidential data out of guest agent runs unless the workspace has an explicit grant, and mark a confidential workspace with `native deny` until it has one.

Optional provider keys go through the hidden local prompt. Never put a key in a command argument or model prompt. The non-coder key store is `~/.config/workerbees/.env` with mode `0600` (override `AGENTS_INC_KEY_STORE`, D99). Operator storage rules are in `docs/DECISIONS.md`.

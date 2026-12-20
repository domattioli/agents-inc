# Confidential inputs and optional providers (D94)

Confidential inputs may reach optional providers only after explicit per-workspace authorization. An install-time `all` choice authorizes ordinary work in every workspace but never confidential inputs. Under `all`, keep confidential data out of guest agent runs unless the workspace has an explicit grant, and mark a confidential workspace with `native deny` until it has one.

One route differs: `agents-inc run --model <free slug>` (D108) sends the operator's own prompt and counts the operator's run as consent. It checks a `native deny` record, and for `confidential` a workspace grant, only when `--classification` is given. Without the flag a denied or ungranted workspace is not checked, so give the flag when the input may be confidential.

Optional provider keys go through the hidden local prompt. Never put a key in a command argument or model prompt. The non-coder key store is `~/.config/workerbees/.env` with mode `0600` (override `AGENTS_INC_KEY_STORE`, D99). Operator storage rules are in `docs/DECISIONS.md`.

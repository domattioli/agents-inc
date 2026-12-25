# Confidential inputs and optional providers (D94)

Confidential inputs may reach optional providers only after explicit per-workspace authorization. An install-time `all` choice authorizes ordinary work in every workspace but never confidential inputs. Under `all`, keep confidential data out of guest agent runs unless the workspace has an explicit grant, and mark a confidential workspace with `native deny` until it has one.

One route differs: `agents-inc run --model <free slug>` (D109) sends the operator's own prompt and counts the operator's run as consent. It checks a `native deny` record, and for `confidential` a workspace grant, only when `--classification` is given. Without the flag a denied or ungranted workspace is not checked, so give the flag when the input may be confidential.

A workspace record file (`native-allow.json`) that cannot be read as valid records is damaged. It may hold a `deny`, so it grants nothing, also under `all`. Native runs on Gemini, Mistral or OpenRouter, and `agents-inc run` on a free model with `--classification`, refuse with `records-damaged`. `native allow` and `native deny` do not rewrite a damaged file; repair it. Removing it drops every deny, so then record each deny again.

Optional provider keys go through the hidden local prompt. Never put a key in a command argument or model prompt. The non-coder key store is `~/.config/workerbees/.env` with mode `0600` (override `AGENTS_INC_KEY_STORE`, D99). Operator storage rules are in `docs/DECISIONS.md`.

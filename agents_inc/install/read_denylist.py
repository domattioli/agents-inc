"""Secret-file read denies shared by dispatch profiles."""
import os
from pathlib import Path

# D99 overrides: one resolver (strip whitespace, expand ~ and ~user) shared by keys.py, native_http.py and runtime.py.
OVERRIDE_ENVS = ("AGENTS_INC_KEY_STORE", "AGENTS_INC_PROJECTS_ENV")
# A Codex Lead scrubs the override variables from the broker env; the resolved deny paths travel here instead.
DENY_PATHS_ENV = "AGENTS_INC_DENY_PATHS"


def expand_override(raw) -> Path | None:
    """Path for an override value, or None when unset or blank."""
    text = (raw or "").strip()
    return Path(os.path.expanduser(text)) if text else None


def override_deny_paths(environ=None) -> list[str]:
    """Resolved (and realpath) override paths to deny, plus those carried in DENY_PATHS_ENV; sorted, unique."""
    environ = os.environ if environ is None else environ
    out = set()
    for name in OVERRIDE_ENVS:
        p = expand_override(environ.get(name))
        if p is not None:
            out.update((str(p), os.path.realpath(p)))
    out.update(x for x in (environ.get(DENY_PATHS_ENV) or "").split(os.pathsep) if x)
    return sorted(out)


# Single read deny list for Claude delegates (--settings Read denies) and Codex delegates
# (anchored /**/ none profile entries); dispatch slot screens are separate and not derived from it.
SECRET_READ_GLOBS = (
    "**/.env", "**/.env.*", "**/*.env", "**/*.pem", "**/*.key", "**/id_rsa*", "**/id_ed25519*", "**/.netrc",
    "**/.npmrc", "**/.pypirc", "**/credentials*", "**/*.p12", "**/*.pfx", "**/.aws/**", "**/.ssh/**", "**/.gnupg/**",
    "**/.git-credentials", "**/*.jks", "**/*.keystore", "**/*.tfvars", "**/.kube/**",
    "**/.docker/config.json", "**/secrets.*", "**/service-account*.json", "**/.htpasswd",
    "**/.config/gh/hosts.yml", "**/.config/gcloud/**")

